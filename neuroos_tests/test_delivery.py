import tempfile
import unittest

from neuroos.quota import ModelBudget
from neuroos.workflow import select_outputs
from neuroos.work_store import WorkStore
from neuroos.work_runtime import WorkRuntime, OllamaGateway
from neuroos_tests.test_work import ScriptedModel, calls, tool, finish


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store=WorkStore(tmp.name)

    def test_check_hints_are_bounded(self):
        self.assertEqual(select_outputs("Create a Word document and PDF about CSV files","auto"),["docx","pdf"])
        self.assertEqual(select_outputs("How to make a PDF","auto"),[])
        self.assertEqual(select_outputs("Make a PPTX from this PDF","auto"),["pptx"])
        self.assertEqual(select_outputs("Create a PDF or Word document","auto"),[])
        with self.assertRaises(ValueError):
            self.store.create("Make a PDF",output_check="pdf",direct_chat=True)
        job=self.store.create("Hello Floki!","auto",output_check="auto")
        self.assertTrue(job["direct_chat"])
        self.assertFalse(job["network_allowed"])

    def test_calculation_cannot_substitute_for_file_delivery(self):
        j=self.store.create("Create a CSV",effort="auto",output_check="auto")
        def correct(job,c):
            self.assertEqual(c["required_output_formats"],["csv"])
            self.assertIn("Missing verified csv",c["recent_errors"][-1])
            return calls(tool("create_artifact",name="real.csv",content="Answer\n42"))
        WorkRuntime(self.store, ScriptedModel(calls(tool("calculate",expression="6*7")),finish,
                                            correct,finish)).run(self.store.claim())
        job=self.store.get(j["id"])
        self.assertEqual(job["status"],"delivered")
        self.assertEqual(len([e for e in job["events"] if e["kind"]=="verification"]),1)

    def test_uncommitted_answer_cannot_publish_final_events(self):
        j=self.store.create("Cancellation")
        self.store.claim()
        self.store.cancel(j["id"])
        self.assertFalse(self.store.update(j["id"],"running","delivered","Unused",output="stale",
            final_events=[("verification",{"receipt_ids":[1]})]))
        result=self.store.get(j["id"])
        self.assertNotIn("verification",[e["kind"] for e in result["events"]])
        self.assertIsNone(result["output"])

    def test_retry_changes_only_automatic_local_model_and_respects_budget(self):
        class Gateway(OllamaGateway):
            def decide(self,job,context):
                if self.name_for_job(job)=="primary":
                    raise OSError("unavailable")
                return {"kind":"answer","text":"Retry successful","evidence":[]}
        gateway=Gateway("primary",{"high":"secondary"})
        for requested,quota,status in [(None,2,"answered"),("primary",2,"blocked"),(None,1,"blocked")]:
            with self.subTest(requested=requested,quota=quota),tempfile.TemporaryDirectory() as tmp:
                store=WorkStore(tmp)
                j=store.create("Ask a question",requested_model=requested)
                WorkRuntime(store,gateway,budget=ModelBudget(local_calls=quota)).run(store.claim())
                final=store.get(j["id"])
                self.assertEqual(final["status"],status)
                self.assertEqual(final["model"],requested or "secondary")
                if requested:
                    self.assertFalse(any(e["kind"]=="fallback" for e in final["events"]))
