import base64
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from neuroos.document_read import extract_document
from neuroos.work_documents import make_document,make_spreadsheet
from neuroos.inputs import validate_inputs
from neuroos.research import Research,Response
from neuroos.work_store import WorkStore
from neuroos.work_tools import Workspace
from neuroos.work_runtime import WorkRuntime
from neuroos_tests.test_work import ScriptedModel,calls,tool,finish

class DocumentArtifactTests(unittest.TestCase):
    def test_real_pdf_office_and_research(self):
        for suffix in (".pdf",".docx",".pptx",".xlsx"):
            if suffix==".xlsx":raw=make_spreadsheet([["Revenue",42]])
            else:raw=make_document(suffix,"Quarterly report",[{"heading":"Revenue","text":"Revenue is 42 units."}])
            with self.subTest(suffix=suffix):
                data=extract_document(raw,suffix)
                self.assertIn("Revenue",data["text"])
                self.assertIn("42",data["text"])
                inputs=validate_inputs([{"name":"report"+suffix,"base64":base64.b64encode(raw).decode()}])
                self.assertEqual(inputs[0][1],"text")
                self.assertIn(b"Revenue",inputs[0][2])
        pdf=make_document(".pdf","Source",[{"heading":"Evidence","text":"A verified excerpt for research."}])
        class Transport:
            def request(self,url,**kwargs):
                self.types=kwargs["types"]
                return Response(url,200,"application/pdf",pdf)
        with tempfile.TemporaryDirectory() as d:
            transport=Transport();research=Research(Path(d),transport)
            result=research.open("https://example.com/report.pdf")
            self.assertIn("application/pdf",transport.types)
            self.assertEqual(result["web_source"]["method"],"pdf_text")
            self.assertIn("A verified excerpt for research.",result["content"])
        with self.assertRaises(ValueError):extract_document(b"invalid",".pdf")
        b=io.BytesIO()
        with zipfile.ZipFile(b,"w") as z:z.writestr("word/document.xml",b"<!DOCTYPE r [<!ENTITY x 'bad'>]><r>&x;</r>")
        with self.assertRaises(ValueError):extract_document(b.getvalue(),".docx")
    def test_revision_export_delete(self):
        with tempfile.TemporaryDirectory() as d:
            store=WorkStore(d);j=store.create("report")
            WorkRuntime(store,ScriptedModel(calls(tool("create_artifact",name="report.txt",content="Original")),finish)).run(store.claim())
            ws=Workspace(store.artifact_dir(j["id"]));original=ws.info("report.txt")
            with self.assertRaises(ValueError):store.revise_artifact(j["id"],"report.txt","bad","Edited")
            revision=store.revise_artifact(j["id"],"report.txt",original["sha256"],"Edited")
            self.assertEqual(ws.read("report.txt"),b"Original");self.assertEqual(ws.read(revision["name"]),b"Edited")
            with zipfile.ZipFile(io.BytesIO(store.export_job(j["id"]))) as z:
                self.assertEqual(z.read("artifacts/report.txt"),b"Original")
                self.assertEqual(z.read("artifacts/"+revision["name"]),b"Edited")
                self.assertEqual(json.loads(z.read("objective.json"))["id"],j["id"])
            child=store.create("follow up",parent_id=j["id"])
            with self.assertRaises(ValueError):store.delete_job(j["id"])
            store.cancel(child["id"]);store.delete_job(child["id"]);store.delete_job(j["id"])
            self.assertFalse(ws.directory.exists())
            with self.assertRaises(ValueError):store.get(j["id"])

    def test_edit_answer_keeps_original_and_exports_real_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=WorkStore(tmp)
            j=store.create("Draft a letter")
            with self.assertRaises(ValueError):
                store.save_writing(j["id"],"Draft","Too soon","txt")
            store.claim()
            store.update(j["id"],"running","answered","Answered",output="Original")
            ws=Workspace(store.artifact_dir(j["id"]))
            for fmt in ("md","txt","docx","pdf"):
                saved=store.save_writing(j["id"],"Draft","New content",fmt)
                raw=ws.read(saved["name"])
                if fmt in ("md","txt"):
                    self.assertEqual(raw,b"New content")
                else:
                    self.assertIn("New content",extract_document(raw,"."+fmt)["text"])
            self.assertEqual(store.get(j["id"])["output"],"Original")
            self.assertEqual(len(ws.list()),4)
            with self.assertRaises(ValueError):
                store.save_writing(j["id"],"Draft","New content","html")

    def test_unicode_pdf_and_table_readback(self):
        from neuroos.layout_artifacts import make_report
        from pypdf import PdfReader
        title="Rapport — Résumé"
        line="Café • €42 — “Été” & <literal>"
        raw=make_document(".pdf",title,[{"heading":"Köln","text":line}])
        table=make_report(".pdf",title,[{"type":"table","heading":"Köln",
                        "columns":["Ville","Coût"],"rows":[["Zürich","€42"]]}])
        for data, expected in [(raw,line),(table,"Zürich")]:
            reader=PdfReader(io.BytesIO(data))
            content=reader.pages[0].extract_text()
            self.assertIn(expected,content)
            self.assertIn(title,content)
            self.assertIn(b"/FontFile2",data)
        with self.assertRaisesRegex(ValueError,"DOCX"):
            make_document(".pdf","Plan",[{"heading":"A","text":"Missing glyph 🛸"}])

    def test_mac_memory_monitor_kills_large_child_and_resumes_large_input(self):
        import os, sys, subprocess
        from neuroos.document_process import _watch
        args = [sys.executable, "-I", "-c"]
        env = {"PATH":os.defpath}
        with self.assertRaisesRegex(ValueError,"memory limit"):
            _watch(args+["import time; time.sleep(3)"], b"", env, 2, 1)
        payload = b"x"*1_000_000
        child = _watch(args+["import sys,time; time.sleep(.1); print(len(sys.stdin.buffer.read()))"],
                       payload, env, 5, 384*1024*1024)
        self.assertEqual(child.stdout.strip(), b"1000000")
        with self.assertRaises(subprocess.TimeoutExpired):
            _watch(args+["import time; time.sleep(3)"], b"", env, .1, 384*1024*1024)
