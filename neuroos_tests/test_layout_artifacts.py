import io
import tempfile
import unittest

from neuroos.layout_artifacts import make_report,make_workbook
from neuroos.office_edit import inspect_artifact,edit_artifact
from neuroos.work_runtime import WorkRuntime
from neuroos.work_store import WorkStore
from neuroos.work_tools import Workspace
from neuroos_tests.test_work import ScriptedModel,calls,tool,finish

BLOCKS=[{"type":"paragraph","heading":"Summary","text":"Revenue increased by 12 units."},
        {"type":"table","heading":"Data","columns":["Month","Revenue"],"rows":[["Jan",42],["Feb",54]]}]
SHEETS=[{"name":"Sales","rows":[["Month","Revenue"],["Jan",42],["Feb",54]],
         "chart":{"type":"line","title":"Revenue","category_column":1,"value_columns":[2]}},
        {"name":"Notes","rows":[["Text"],["=2+2"]],"chart":None}]

class LayoutArtifactTests(unittest.TestCase):
    def test_report_native_tables_and_verified_revisions(self):
        from docx import Document
        from pptx import Presentation
        from pypdf import PdfReader
        for ext in (".docx",".pptx",".pdf"):
            with self.subTest(ext=ext):
                raw=make_report(ext,"Quarterly report",BLOCKS)
                if ext==".pdf":
                    text=" ".join(p.extract_text() for p in PdfReader(io.BytesIO(raw)).pages)
                    self.assertIn("54",text);self.assertIn("Revenue",text);continue
                schema=inspect_artifact(raw,ext)
                field=next(f for f in schema["fields"] if f["value"]=="54")
                changed=edit_artifact(raw,ext,[{"id":field["id"],"value":"60"}])
                self.assertEqual(next(f["value"] for f in inspect_artifact(changed,ext)["fields"] if f["id"]==field["id"]),"60")
                if ext==".docx":
                    self.assertEqual(Document(io.BytesIO(changed)).tables[0].cell(2,1).text,"60")
                    self.assertEqual(Document(io.BytesIO(raw)).tables[0].cell(2,1).text,"54")
                else:
                    self.assertEqual(Presentation(io.BytesIO(changed)).slides[2].shapes[1].table.cell(2,1).text,"60")
                    self.assertEqual(Presentation(io.BytesIO(raw)).slides[2].shapes[1].table.cell(2,1).text,"54")

    def test_native_chart_data_and_immutable_workbook_edit(self):
        from openpyxl import load_workbook
        raw=make_workbook(SHEETS);book=load_workbook(io.BytesIO(raw))
        self.assertEqual(book.sheetnames,["Sales","Notes"])
        self.assertEqual(book["Notes"]["A2"].data_type,"s")
        self.assertEqual(book["Notes"]["A2"].value,"=2+2")
        self.assertEqual(len(book["Sales"]._charts),1)
        self.assertEqual(book["Sales"]._charts[0].series[0].val.numRef.f,"'Sales'!$B$2:$B$3")
        book.close()
        changed=edit_artifact(raw,".xlsx",[{"id":"s0cB3","value":60}])
        book=load_workbook(io.BytesIO(changed));self.assertEqual(book["Sales"]["B3"].value,60)
        self.assertEqual(len(book["Sales"]._charts),1);book.close()

    def test_real_runtime_receipts_and_invalid_layouts(self):
        with tempfile.TemporaryDirectory() as d:
            store=WorkStore(d);j=store.create("Build a report and workbook")
            model=ScriptedModel(calls(tool("create_report",name="report.docx",title="Report",blocks=BLOCKS)),
                                calls(tool("create_workbook",name="book.xlsx",sheets=SHEETS)),finish)
            WorkRuntime(store,model).run(store.claim())
            result=store.get(j["id"]);self.assertEqual(result["status"],"delivered")
            self.assertEqual({a["name"] for a in Workspace(store.artifact_dir(j["id"])).list()},{"report.docx","book.xlsx"})
        with self.assertRaises(ValueError):make_report(".pdf","Report",[{"type":"html","heading":"Bad","text":"<script>"}])
        with self.assertRaises(ValueError):make_workbook([{**SHEETS[0],"chart":{**SHEETS[0]["chart"],"value_columns":[1]}}])
        with self.assertRaises(ValueError):make_workbook([SHEETS[0],SHEETS[0]])
