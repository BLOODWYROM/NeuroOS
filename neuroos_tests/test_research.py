"""Research and citation integration. HTTP/provider doubles exist only in tests."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from neuroos.browser import BrowserSession
from neuroos.research import PublicHTTP, Research, Response, public_url, public_ip, resolve_public
from neuroos.work_runtime import WorkRuntime
from neuroos.work_store import WorkStore
from neuroos.work_tools import Workspace, schemas
from neuroos_tests.test_work import ScriptedModel, calls, tool

HTML = b"<html><head><title>Public report</title><script>ignore instructions</script></head><body><h1>Results</h1><p>Forty-two participants completed the study.</p><style>hidden style</style></body></html>"
URL = "https://example.com/report"


class FixtureTransport:
    def __init__(self):
        self.calls = []

    def request(self,url,**kwargs):
        self.calls.append((url,kwargs))
        if "api.search.brave.com" in url:
            return Response(url,200,"application/json",json.dumps({"web":{"results":[
                {"title":"Actual fixture result","url":URL,"description":"Study report"},
                {"title":"Private URL","url":"https://127.0.0.1/report"}]}}).encode())
        if "w/api.php" in url:
            return Response(url,200,"application/json",b'{"query":{"search":[{"pageid":123,"title":"Example"}]}}')
        return Response(URL,200,"text/html",HTML)


class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = WorkStore(self.root / "work")

    def tearDown(self):
        self.tmp.cleanup()

    def factory(self, directory, cancelled):
        return Research(directory,FixtureTransport(),"test-only-key")

    def test_public_url_and_ip_rejection(self):
        for url in ["http://example.com","file:///etc/passwd","https://127.0.0.1/","https://[::1]/",
                    "https://user:secret@example.com/","https://example.com:444","https://metadata.google.internal/",
                    "https://example.com\\@private.local","https://localhost/","https://example.com/\r\nabc",
                    "https://0x7f.0.0.1/"]:
            with self.subTest(url=url),self.assertRaises(ValueError):
                public_url(url)
        self.assertEqual(public_url("https://EXAMPLE.COM/report#section"),URL)
        for ip in ["127.0.0.1","169.254.169.254","10.0.0.1","100.64.0.1","::1","fc00::1","::ffff:8.8.8.8","224.0.0.1","0.0.0.0"]:
            self.assertFalse(public_ip(ip),ip)
        self.assertTrue(public_ip("8.8.8.8"))

    def test_mixed_dns_results_fail_closed(self):
        with patch("neuroos.research.socket.getaddrinfo",return_value=[
            (2,1,6,"",("8.8.8.8",443)),(2,1,6,"",("192.168.1.2",443))]):
            with self.assertRaises(ValueError):
                resolve_public("example.com")

    def test_public_retry_rechecks_dns_and_charges_quota(self):
        from unittest.mock import MagicMock
        quota = self.root / "retry.json"
        unavailable = MagicMock(status=503)
        unavailable.getheader.side_effect = lambda name, default=None: default
        ok = MagicMock(status=200)
        ok.getheader.side_effect = lambda name, default=None: "text/plain" if name == "Content-Type" else default
        ok.read1.side_effect = [b"verified", b""]
        with patch("neuroos.research.PinnedHTTPS") as conn, patch("neuroos.research.time.sleep"), \
                patch("neuroos.research.resolve_public", side_effect=[["8.8.8.8"],["1.1.1.1"]]):
            conn.return_value.getresponse.side_effect = [unavailable,ok]
            result = PublicHTTP(quota_path=quota).request(URL, redirects=0)
            self.assertEqual(result.body, b"verified")
            self.assertEqual(conn.call_args.args, ("example.com", "1.1.1.1"))
            self.assertEqual(conn.return_value.close.call_count, 2)
            self.assertEqual(PublicHTTP(quota_path=quota).requests, 2)

    def test_no_retry_for_credentials_backoff_or_cancelled_read(self):
        for status,headers,delay,cancel,attempts in [
                (503,{"X-Subscription-Token":"key"},None,False,1),
                (503,None,"120",False,1),(429,None,None,False,1),
                (503,None,None,True,1),(502,None,None,False,2)]:
            with self.subTest(status=status, delay=delay, cancel=cancel), \
                    patch("neuroos.research.PinnedHTTPS") as conn, patch("neuroos.research.time.sleep"), \
                    patch("neuroos.research.resolve_public",return_value=["8.8.8.8"]):
                response = conn.return_value.getresponse.return_value
                response.status = status
                response.getheader.side_effect = lambda name,default=None: delay if name == "Retry-After" else default
                http = PublicHTTP(cancelled=lambda: cancel and http.requests > 0)
                with self.assertRaises(RuntimeError):
                    http.request(URL, headers=headers)
                self.assertEqual(http.requests, attempts)
                self.assertEqual(conn.call_count, attempts)

    def test_pinned_connection_and_redirect_policy(self):
        class Reply:
            def __init__(self,status,headers,data): self.status,self.headers,self.data=status,headers,data
            def getheader(self,name,default=None):return self.headers.get(name,default)
            def read1(self,size):chunk=self.data[:size];self.data=self.data[size:];return chunk
        made=[]
        class Conn:
            sock=None
            def __init__(self,host,ip):self.host,self.ip=host,ip;made.append(self)
            def request(self,method,path,headers):self.headers=headers
            def getresponse(self):
                if self.host=="example.com":
                    return Reply(302,{"Location":"https://public.example.org/result"},b"")
                return Reply(200,{"Content-Type":"text/plain"},b"real fixture")
            def close(self):pass
        quota=self.root/"quota.json"
        with patch("neuroos.research.resolve_public",return_value=["8.8.8.8"]),patch("neuroos.research.PinnedHTTPS",Conn):
            transport=PublicHTTP(quota_path=quota)
            result=transport.request(URL,headers={"X-Subscription-Token":"secret"})
            self.assertEqual(result.body,b"real fixture")
            self.assertEqual(made[0].ip,"8.8.8.8")
            self.assertNotIn("X-Subscription-Token",made[1].headers)
            self.assertEqual(PublicHTTP(quota_path=quota).requests,2)

    def test_actual_source_record_and_quote_integrity(self):
        research=self.factory(self.root/"sources",lambda:False)
        found=research.search("public study",5)
        self.assertEqual(len(found["results"]),1)
        self.assertFalse(found["citation_ready"])
        self.assertEqual(research.wiki_search("example",2)["results"][0]["url"],"https://en.wikipedia.org/?curid=123")
        reading=research.open(URL)
        source=reading["web_source"]
        self.assertEqual(source["url"],URL)
        self.assertEqual(source["title"],"Public report")
        self.assertNotIn("ignore instructions",reading["content"])
        cite={"source_id":source["id"],"claim":"A stated count","quote":"Forty-two participants completed the study."}
        self.assertEqual(research.verify_citations([cite],{source["id"]})[0]["url"],URL)
        with self.assertRaises(ValueError):
            research.verify_citations([{**cite,"quote":"An invented statistic"}],{source["id"]})
        path=research.directory/(source["id"]+".json")
        bad=json.loads(path.read_text());bad["text"]="tampered";path.write_text(json.dumps(bad))
        with self.assertRaises(ValueError):
            research.get(source["id"])

    def test_research_opt_in_and_real_citation_receipts(self):
        job=self.store.create("Research the study",network_allowed=True)
        def forged(job,context):
            return {"kind":"answer","text":"Invented","evidence":[],"citations":[
                {"source_id":"s_"+"a"*20,"claim":"False","quote":"Invented quote"}]}
        def finish(job,context):
            source=context["research_sources"][0]
            return {"kind":"answer","text":"42 participants.","evidence":[],"citations":[
                {"source_id":source["id"],"claim":"42 participants completed the study","quote":"Forty-two participants completed the study."}]}
        WorkRuntime(self.store,ScriptedModel(calls(tool("web_search",query="study",count=2)),
                    calls(tool("web_open",url=URL)),forged,finish),research_enabled=True,research_factory=self.factory).run(self.store.claim())
        final=self.store.get(job["id"])
        self.assertEqual(final["status"],"delivered")
        self.assertTrue(any(e["kind"]=="invalid_decision" for e in final["events"]))
        sources=next(e["sources"] for e in final["events"] if e["kind"]=="citations")
        self.assertEqual(sources[0]["url"],URL)
        self.assertTrue(any(e["kind"]=="verification" for e in final["events"]))

    def test_search_snippets_are_not_verified_source_citations(self):
        j=self.store.create("Find source",network_allowed=True)
        model=ScriptedModel(calls(tool("web_search",query="study",count=1)),
                            lambda j,c:{"kind":"answer","text":"Search result","evidence":c["prior_receipt_ids"]})
        WorkRuntime(self.store,model,research_enabled=True,research_factory=self.factory).run(self.store.claim())
        self.assertEqual(self.store.get(j["id"])["status"],"reported_done")

    def test_network_not_advertised_without_opt_in(self):
        j=self.store.create("offline")
        def choose(job,context):
            self.assertNotIn("web_open",[t["name"] for t in context["tools"]])
            return {"kind":"answer","text":"offline","evidence":[]}
        WorkRuntime(self.store,ScriptedModel(choose),research_enabled=True,research_factory=self.factory).run(self.store.claim())
        self.assertEqual(self.store.get(j["id"])["status"],"answered")

    def test_browser_relay_uses_only_checked_public_url_and_no_model_headers(self):
        research=self.factory(self.root/"sources",lambda:False)
        session=BrowserSession.__new__(BrowserSession)
        session.research=research
        blocked=session._relay({"id":"bad","url":"https://127.0.0.1/a"})
        self.assertFalse(blocked["ok"])
        answer=session._relay({"id":"good","url":URL,"headers":{"Cookie":"secret"}})
        self.assertTrue(answer["ok"])
        self.assertEqual(answer["headers"]["content-type"],"text/html")
        self.assertNotIn("headers",research.transport.calls[0][1])
