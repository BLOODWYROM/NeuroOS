import base64
import hashlib
import io
from pathlib import Path
import re
import tempfile
import unittest

from PIL import Image

from neuroos.dashboards import dashboard_bytes, dashboard_schema, analyze_csv, chart_png
from neuroos.work_store import WorkStore
from neuroos.work_tools import Workspace
from neuroos.work_runtime import WorkRuntime
from neuroos_tests.test_components_extended import TABLE, CALC, FORM, LINE
from neuroos_tests.test_work import ScriptedModel, calls, tool, finish

DATA = b"Team,Revenue\nAlpha,1.2\nBeta,10\nAlpha,2.3\n"
ARGS = {"csv":"sales.csv","origin":"attachment","group":"Team","value":"Revenue","name":"report.html"}


class DashboardTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws=Workspace(Path(tmp.name))

    def test_preview_before_receipt_and_source_fallback(self):
        from neuroos.dashboards import dashboard_preview
        data=dashboard_bytes("Calculation",[CALC])
        self.assertEqual(dashboard_preview(data),{"title":"Calculation","components":[CALC]})
        self.assertEqual(dashboard_preview(data+b"<p>Other HTML</p>"),{"kind":"source"})
        self.assertEqual(dashboard_preview(b"<html>Custom page</html>"),{"kind":"source"})
        previous=data+b"<!-- older footer -->"
        receipt={"kind":"receipt","ok":True,"result":{"dashboard":True,
                 "artifact":{"sha256":hashlib.sha256(previous).hexdigest()}}}
        self.assertEqual(dashboard_preview(previous,receipts=[receipt])["title"],"Calculation")

    def test_portable_uses_only_trusted_renderer(self):
        title="</script><script>untrusted()</script>"
        data=dashboard_bytes(title,[TABLE,CALC,FORM,LINE])
        self.assertNotIn(b"<script>untrusted",data)
        self.assertNotIn(b"<script>not code",data)
        self.assertEqual(dashboard_schema(data),{"title":title,"components":[TABLE,CALC,FORM,LINE]})
        script=re.search(rb"<script>(.*)</script>",data,re.S).group(1)
        self.assertIn(b"script-src 'sha256-"+base64.b64encode(hashlib.sha256(script).digest()),data)
        self.assertNotIn(b"innerHTML",script)
        with self.assertRaises(ValueError):
            dashboard_bytes("Bad",[{**TABLE,"script":"anything"}])
        with self.assertRaises(ValueError):
            dashboard_schema(b"<html><script>no()</script></html>")

    def test_attachment_approval_runtime_and_readback(self):
        store=WorkStore(self.ws.directory/"work")
        j=store.create("Analyze",attachments=[{"name":"sales.csv","base64":base64.b64encode(DATA).decode()}],approve_writes=True)
        model=ScriptedModel(calls(tool("analyze_csv",**ARGS)),finish)
        WorkRuntime(store,model).run(store.claim())
        pending=store.get(j["id"])["pending"]
        store.decide(j["id"],True,pending["id"])
        WorkRuntime(store,model).run(store.claim())
        self.assertEqual(store.get(j["id"])["status"],"delivered")
        data=Workspace(store.artifact_dir(j["id"])).read("report.html")
        table,bars=dashboard_schema(data)["components"]
        self.assertEqual(table["rows"][0],["Alpha",2,"3.5","1.75","1.75","1.2","2.3"])
        self.assertEqual(bars["items"][1]["value"],10)

    def test_csv_integrity_and_malformed_records(self):
        self.ws.create("sales.csv",DATA)
        result=analyze_csv(self.ws,{**ARGS,"origin":"artifact"})
        receipt={"ok":True,"result":result}
        self.assertTrue(WorkRuntime._receipt_valid(receipt,self.ws))
        (self.ws.directory/"sales.csv").write_bytes(b"changed")
        self.assertFalse(WorkRuntime._receipt_valid(receipt,self.ws))
        for raw in [b"Alpha,NaN",b"Alpha,=1+1",b"Missing",b"Too,many,fields",b"Alpha,1e99"]:
            self.ws.csv_inputs["sales.csv"]=DATA+raw
            with self.assertRaisesRegex(ValueError,"row|rectangular"):
                analyze_csv(self.ws,ARGS)

    def test_chart_is_a_real_verified_png(self):
        args={"name":"result.png","title":"Revenue","items":[{"label":"A","value":12},{"label":"B","value":0}]}
        result=chart_png(self.ws,args)
        data=self.ws.read(result["artifact"]["name"])
        with Image.open(io.BytesIO(data)) as chart:
            self.assertEqual(chart.format,"PNG")
            self.assertEqual(chart.info["Title"],"Revenue")
            self.assertNotEqual(chart.getpixel((400,148)),chart.getpixel((400,208)))
        with self.assertRaises(ValueError):
            chart_png(self.ws,{**args,"items":[{"label":"A","value":-1}]})
