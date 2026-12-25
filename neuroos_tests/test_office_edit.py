import io
import tempfile
import unittest
from pathlib import Path
from neuroos.office_edit import inspect_artifact, edit_artifact
from neuroos.work_documents import make_document, make_spreadsheet
from neuroos.work_store import WorkStore
from neuroos.work_tools import Workspace


class OfficeEditTests(unittest.TestCase):
    def test_word_and_powerpoint_revisions_reopen_and_keep_shape_structure(self):
        from docx import Document
        from pptx import Presentation
        for suffix in (".docx",".pptx"):
            with self.subTest(format=suffix), tempfile.TemporaryDirectory() as tmp:
                store=WorkStore(tmp);job=store.create("document")
                store.cancel(job["id"])
                ws=Workspace(store.artifact_dir(job["id"]))
                raw=make_document(suffix,"Before",[{"heading":"Section","text":"Original body"}])
                original=ws.create("report"+suffix,raw)
                schema=store.office_fields(job["id"],original["name"])
                field=next(f for f in schema["fields"] if f["value"]=="Before")
                result=store.revise_office(job["id"],original["name"],original["sha256"],[{"id":field["id"],"value":"After"}])
                self.assertNotEqual(original["name"],result["name"])
                self.assertEqual(ws.read(original["name"]),raw)
                edited=ws.read(result["name"])
                if suffix==".docx":
                    doc=Document(io.BytesIO(edited))
                    self.assertEqual(doc.paragraphs[0].text,"After")
                    self.assertEqual(doc.paragraphs[0].style.name,"Title")
                    self.assertEqual(doc.paragraphs[2].text,"Original body")
                else:
                    deck=Presentation(io.BytesIO(edited))
                    self.assertEqual(len(deck.slides),2)
                    self.assertEqual(deck.slides[0].shapes.title.text,"After")
                    self.assertIn("Original body",deck.slides[1].placeholders[1].text)
                self.assertTrue(any(e["kind"]=="artifact_revision" for e in store.get(job["id"])["events"]))

    def test_excel_literal_types_and_no_formula_injection(self):
        from openpyxl import load_workbook
        raw=make_spreadsheet([["Item","Quantity"],["Example",12]])
        edits=[{"id":"s0cB2","value":42},{"id":"s0cA2","value":"=1+1"}]
        new=edit_artifact(raw,".xlsx",edits)
        book=load_workbook(io.BytesIO(new),data_only=False)
        try:
            self.assertEqual(book.active["B2"].value,42)
            self.assertEqual(book.active["A2"].value,"=1+1")
            self.assertEqual(book.active["A2"].data_type,"s")
            self.assertEqual(book.active.freeze_panes,"A2")
            self.assertTrue(book.active["A1"].font.bold)
        finally:book.close()

    def test_reject_active_or_stale_revision_and_unknown_or_duplicate_field(self):
        raw=make_document(".docx","Title",[{"heading":"H","text":"Body"}])
        with tempfile.TemporaryDirectory() as tmp:
            store=WorkStore(tmp);job=store.create("document")
            ws=Workspace(store.artifact_dir(job["id"]));file=ws.create("x.docx",raw)
            with self.assertRaises(ValueError):store.office_fields(job["id"],"x.docx")
            store.cancel(job["id"])
            with self.assertRaises(ValueError):store.revise_office(job["id"],"x.docx","stale",[{"id":"p0","value":"Changed"}])
            for changes in ([{"id":"missing","value":"bad"}],[{"id":"p0","value":"a"},{"id":"p0","value":"b"}]):
                with self.assertRaises(ValueError):store.revise_office(job["id"],"x.docx",file["sha256"],changes)
            self.assertEqual(len(ws.list()),1)

    def test_reject_formula_bearing_workbook(self):
        from openpyxl import Workbook
        workbook=Workbook();workbook.active["A1"]="=1+1"
        output=io.BytesIO();workbook.save(output)
        with self.assertRaises(ValueError):inspect_artifact(output.getvalue(),".xlsx")

    def test_http_editor_roundtrip(self):
        import http.client,json,re,threading
        from neuroos.server import make_server
        with tempfile.TemporaryDirectory() as tmp:
            store=WorkStore(tmp);job=store.create("document");store.cancel(job["id"])
            ws=Workspace(store.artifact_dir(job["id"]));ws.create("test.docx",make_document(".docx","Before",[{"heading":"H","text":"Body"}]))
            server,controller=make_server(0,":memory:",tmp)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            port=server.server_port
            def req(method,path,data=None,token=None):
                c=http.client.HTTPConnection("127.0.0.1",port,timeout=20)
                try:
                    headers={"Origin":f"http://127.0.0.1:{port}","Content-Type":"application/json"}
                    if token:headers["X-NeuroOS-Token"]=token
                    c.request(method,path,json.dumps(data) if data is not None else None,headers)
                    r=c.getresponse();return r.status,r.read()
                finally:c.close()
            try:
                token=re.search(rb'name="neuroos-token" content="([^"]+)"',req("GET","/")[1]).group(1).decode()
                path="/api/work/jobs/"+job["id"]
                self.assertEqual(req("GET",path+"/files/test.docx/editor")[0],403)
                status,data=req("GET",path+"/files/test.docx/editor",token=token)
                self.assertEqual(status,200);schema=json.loads(data)
                status,data=req("POST",path+"/revise-office",{"name":"test.docx","expected_sha":schema["sha256"],"changes":[{"id":"p0","value":"After via HTTP"}]},token)
                self.assertEqual(status,201);name=json.loads(data)["name"]
                status,result=req("GET",path+"/files/"+name,token=token)
                self.assertEqual(status,200)
                self.assertEqual(inspect_artifact(result,".docx")["fields"][0]["value"],"After via HTTP")
            finally:server.shutdown();server.server_close();thread.join();controller.memory.close()
