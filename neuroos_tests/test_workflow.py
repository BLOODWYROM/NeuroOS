import tempfile
import unittest

from neuroos.work_store import WorkStore
from neuroos.work_runtime import WorkRuntime
from neuroos.workflow import check_plan, check_review, research_report
from neuroos.research import Research, Response
from neuroos_tests.test_work import ScriptedModel, calls, tool, finish


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = WorkStore(tmp.name)

    def test_plan_rejects_cycles_fabricated_and_out_of_order_receipts(self):
        first = dict(task="Read", after=[], evidence=[3])
        next_step = dict(task="Write", after=[1], evidence=[4])
        for changes in ({"after":[2]}, {"after":[True]}, {"evidence":[5]}, {"evidence":[3]},
                        {"evidence":[2]}, {"evidence":[]}, {"task":"\n"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                check_plan([first, {**next_step, **changes}], {2,3,4}, final=True)
        check_plan([first, next_step], {3,4}, final=True)

    def test_plan_survives_approval_and_requires_updated_evidence(self):
        self.store.create("Calculate and save", effort="high", approve_writes=True)
        def plan(ids):
            return [dict(task="Calculate", after=[], evidence=ids[:1]),
                    dict(task="Save result", after=[1], evidence=ids[1:])]
        def write(job, context):
            return {**calls(tool("create_artifact",name="answer.txt",content="42")),
                    "plan":plan(context["prior_receipt_ids"])}
        model = ScriptedModel({**calls(tool("calculate",expression="6*7")), "plan":plan([])}, write)
        WorkRuntime(self.store,model).run(self.store.claim())
        job = self.store.list()[0]
        self.assertEqual(job["status"],"awaiting_approval")
        self.store.decide(job["id"],True,job["pending"]["id"])
        def complete(job, context):
            self.assertIn("Complete remaining",context["recent_errors"][-1])
            self.assertEqual(context["planning"]["steps"],plan(context["prior_receipt_ids"][:1]))
            return {**finish(job, context),"plan":plan(context["prior_receipt_ids"])}
        WorkRuntime(self.store,ScriptedModel(finish,complete)).run(self.store.claim())
        self.assertEqual(self.store.list()[0]["status"],"delivered")

    def test_deep_research_requires_opt_in_and_worker(self):
        with self.assertRaises(ValueError):
            self.store.create("Compare",deep_research=True)
        job = self.store.create("Compare","auto",network_allowed=True,deep_research=True)
        self.assertEqual(job["effort"],"extra_high")
        WorkRuntime(self.store,ScriptedModel()).run(self.store.claim())
        failed=self.store.get(job["id"])
        self.assertEqual(failed["status"],"blocked")
        with self.assertRaises(ValueError):
            research_report(failed)

    def test_deep_research_rejects_duplicate_sites_and_text(self):
        a={"url":"https://example.com/","sha256":"a"}
        for b in [dict(a,url="https://second.org/"),dict(a,url="https://www.example.com/b",sha256="b")]:
            with self.assertRaisesRegex(ValueError,"two different hosts"):
                check_review(None,[a,b])

    def test_deep_research_repairs_missing_evidence_and_exports(self):
        job=self.store.create("Compare",network_allowed=True,deep_research=True)
        pages={"https://first.org/":"Ten participants.", "https://second.org/":"Eleven participants."}
        class Transport:
            def request(self,url,**kwargs):
                return Response(url,200,"text/plain",pages[url].encode())
        def compare(j,c):
            sources=c["research_sources"]
            return {"kind":"answer","text":"Counts differ","evidence":[],
                    "citations":[dict(source_id=s["id"],claim="Count",quote=pages[s["url"]]) for s in sources],
                    "review":{"comparison":"Different counts","limitations":"Dates unclear",
                              "sources":[dict(source_id=s["id"],assessment="Undated") for s in sources]}}
        def incomplete(j,c):
            decision=compare(j,c)
            decision["review"]["sources"].pop()
            return decision
        model=ScriptedModel(finish,calls(tool("web_open",url="https://first.org/")),compare,
                            calls(tool("web_open",url="https://second.org/")),incomplete,compare)
        WorkRuntime(self.store,model,research_enabled=True,
                    research_factory=lambda d,c:Research(d,Transport())).run(self.store.claim())
        result=self.store.get(job["id"])
        self.assertEqual(result["status"],"delivered")
        self.assertEqual(sum(e["kind"]=="invalid_decision" for e in result["events"]),3)
        report=research_report(result).decode()
        for expected in [*pages,*pages.values(),"Different counts","Dates unclear","Undated","SHA-256"]:
            self.assertIn(expected,report)
