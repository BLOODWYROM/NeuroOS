import tempfile
import unittest
from neuroos.mcp_client import MCPClient
from neuroos.work_store import WorkStore
from neuroos.work_runtime import WorkRuntime
from neuroos_tests.test_work import ScriptedModel,calls,tool,finish

class MCPTests(unittest.TestCase):
    def test_allowlist_schema_and_exact_approval(self):
        class Transport:
            def __init__(self):self.calls=[];self.schema={"type":"object","properties":{"q":{"type":"string","maxLength":50}},"required":["q"],"additionalProperties":False}
            def request(self,method,params):
                self.calls.append(method)
                if method=="tools/list":return {"tools":[{"name":"search","inputSchema":self.schema},{"name":"other","inputSchema":self.schema}]}
                return {"content":[{"type":"text","text":"Observed remote result"}]}
        t=Transport();client=MCPClient(t,["search"]);schema=client.list()["tools"][0]
        self.assertEqual(schema["name"],"search")
        with self.assertRaises(ValueError):client.call("other","{}",schema["schema_sha256"])
        with tempfile.TemporaryDirectory() as d:
            store=WorkStore(d);j=store.create("search",mcp_allowed=True)
            call=tool("mcp_call",name="search",arguments_json='{"q":"test"}',schema_sha256=schema["schema_sha256"])
            WorkRuntime(store,ScriptedModel(calls(call)),mcp_client=client).run(store.claim())
            paused=store.get(j["id"]);self.assertEqual(paused["status"],"awaiting_approval");self.assertNotIn("tools/call",t.calls)
            store.decide(j["id"],True,paused["pending"]["id"])
            WorkRuntime(store,ScriptedModel(finish),mcp_client=client).run(store.claim())
            self.assertEqual(store.get(j["id"])["status"],"delivered");self.assertEqual(t.calls.count("tools/call"),1)
            t.schema={"type":"object","properties":{"q":{"type":"string","maxLength":10}}}
            with self.assertRaises(ValueError):client.call("search",'{"q":"test"}',schema["schema_sha256"])
            self.assertEqual(t.calls.count("tools/call"),1)
            with self.assertRaises(ValueError):store.create("network",parent_id=j["id"],network_allowed=True)
