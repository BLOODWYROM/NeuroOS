"""No unconfigured tools in model schemas; exact approved public downloads."""
import tempfile
import unittest
from pathlib import Path
from neuroos.research import Research, Response
from neuroos.work_tools import Workspace, schemas, validate_call, web_download
from neuroos.work_runtime import WorkRuntime
from neuroos.work_store import WorkStore
from neuroos_tests.test_work import ScriptedModel, calls, tool


class FixtureTransport:
    def __init__(self, mime="text/plain", data=b"public evidence"):
        self.requests=[];self.mime=mime;self.data=data
    def request(self,url,**kwargs):
        self.requests.append(url)
        return Response(url,200,self.mime,self.data)


class BrowserPermissionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.store=WorkStore(self.root/"work")

    def test_tool_schema_filters_unconfigured_external_capabilities(self):
        ws=Workspace(self.root)
        shown={record["name"] for record in schemas(ws)}
        for name in ("mcp_list","mcp_call","github_tree","github_read","connected_read","browser_navigate","web_download"):
            self.assertNotIn(name,shown)
        with self.assertRaises(ValueError):
            validate_call(tool("mcp_list"),ws)
        ws.mcp=object()
        self.assertIn("mcp_list",{record["name"] for record in schemas(ws)})
        self.assertNotIn("connected_read",{record["name"] for record in schemas(ws)})

    def test_public_download_waits_for_exact_approval_and_hashes_bytes(self):
        transport=FixtureTransport()
        job=self.store.create("save public source",network_allowed=True)
        model=ScriptedModel(calls(tool("web_download",url="https://example.com/data.txt",name="data.txt")),
                            {"kind":"answer","text":"Saved source","evidence":[]})
        runtime=WorkRuntime(self.store,model,research_enabled=True,research_factory=lambda directory,cancel:Research(directory,transport))
        runtime.run(self.store.claim())
        waiting=self.store.get(job["id"])
        self.assertEqual(waiting["status"],"awaiting_approval")
        self.assertFalse(transport.requests)
        self.store.decide(job["id"],True,waiting["pending"]["id"])
        runtime.run(self.store.claim())
        result=self.store.get(job["id"])
        self.assertEqual(transport.requests,["https://example.com/data.txt"])
        ws=Workspace(self.store.artifact_dir(job["id"]))
        self.assertEqual(ws.read("data.txt"),b"public evidence")
        receipt=next(e for e in result["events"] if e["kind"]=="receipt")
        self.assertEqual(receipt["result"]["artifact"],ws.info("data.txt"))
        self.assertTrue(receipt["result"]["untrusted"])

    def test_download_rejects_wrong_content_private_url_and_executable(self):
        transport=FixtureTransport("text/html",b"<script>ignored</script>")
        ws=Workspace(self.root,research=Research(self.root/"research",transport))
        for url,name in [("https://example.com/","document.pdf"),("https://example.com/","bad.html"),("https://127.0.0.1/","file.txt")]:
            with self.assertRaises(ValueError):web_download(ws,{"url":url,"name":name})
        self.assertFalse((self.root/"document.pdf").exists())
        self.assertEqual(len(transport.requests),1)

    def test_visual_point_is_bounded_and_approval_required(self):
        call=tool("browser_click_at",observation_id="visible",x=1279,y=799)
        self.assertTrue(validate_call(call).approval)
        for x,y in [(1280,0),(-1,1),(2,800),(True,0)]:
            with self.assertRaises(ValueError):validate_call(tool("browser_click_at",observation_id="visible",x=x,y=y))
