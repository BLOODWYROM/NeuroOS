import json
import tempfile
import threading
import unittest
from unittest.mock import patch

from neuroos import macos_login
from neuroos.queue_signal import listener, notify
from neuroos.work_runtime import OllamaGateway, WorkRuntime
from neuroos.work_store import WorkStore


class LatencyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = WorkStore(tmp.name)

    def test_first_safe_chunk_is_durable_before_next_frame(self):
        job = self.store.create("Hi", direct_chat=True)
        def frames(payload):
            self.assertEqual(payload["messages"][-1]["content"], "Hi")
            yield {"message":{"content":"ßHi<t"}}
            partial = self.store.get(job["id"])
            self.assertEqual(partial["status"], "running")
            self.assertEqual(partial["events"][-1]["delta"], "ßHi")
            yield {"message":{"content":"HiNk>PRIVATE</TH"}}
            yield {"message":{"content":"INK>!"}}
            yield {"done":True}
        with patch("neuroos.planners.LocalModelPlanner.request_stream", side_effect=frames):
            WorkRuntime(self.store, OllamaGateway("local")).run(self.store.claim())
        answer = self.store.get(job["id"])
        self.assertEqual(answer["output"], "ßHi!")
        self.assertNotIn("PRIVATE", json.dumps(answer))

    def test_cursor_is_scoped_and_pages_through_terminal_events(self):
        a = self.store.create("one")["id"]
        b = self.store.create("two")["id"]
        for i in range(71):
            self.store.event(a, "answer_delta", {"delta":str(i)})
        self.store.event(b, "answer_delta", {"delta":"another conversation"})
        self.store.cancel(a)
        with self.store.connect() as db:
            state, first = self.store.event_page(db, a, 0)
            self.assertEqual(state, "cancelled")
            self.assertEqual(len(first), 64)
            self.assertFalse(db.in_transaction)
            _, rest = self.store.event_page(db, a, first[-1]["seq"])
            self.assertEqual(first + rest, self.store.get(a)["events"])
            self.assertEqual(self.store.event_page(db, a, rest[-1]["seq"])[1], [])

    def test_arithmetic_has_a_real_receipt_and_no_model_round(self):
        for goal, value in [("Compute 7 * (8 - 2)", "42"), ("What is 123456789012 + 1?", "123456789013")]:
            j = self.store.create(goal, "auto", output_check="auto")
            WorkRuntime(self.store, None).run(self.store.claim())
            result = self.store.get(j["id"])
            self.assertEqual((result["status"], result["rounds"]), ("delivered", 0))
            self.assertTrue(result["output"].endswith(" = "+value))
            receipt = next(e for e in result["events"] if e["kind"] == "receipt")
            self.assertEqual(receipt["result"]["value"], value)
            self.assertEqual(result["events"][-2]["receipt_ids"], [receipt["seq"]])

    def test_invalid_arithmetic_cannot_report_success(self):
        j = self.store.create("Calculate 1/0", "instant", output_check="auto")
        WorkRuntime(self.store, None).run(self.store.claim())
        result = self.store.get(j["id"])
        self.assertEqual(result["status"], "blocked")
        self.assertNotIn("verification", [e["kind"] for e in result["events"]])

    def test_automatic_routing_is_conservative(self):
        def route(goal, **opts):
            return self.store.create(goal, "auto", output_check="auto", **opts)
        self.assertTrue(route("Explain recursion")["direct_chat"])
        self.assertTrue(route("What is the difference between a stack and a queue?")["direct_chat"])
        for goal, options in [("Explain recursion", {"network_allowed":True}),
                              ("What is the current time?", {}), ("Explain today's news", {}),
                              ("Calculate 3+4 and write a report", {}),
                              ("3+4", {"requested_model":"custom"}), ("2025-12-25", {}),
                              ("Explain recursion", {"memory_enabled":True})]:
            job = route(goal, **options)
            self.assertFalse(job["direct_chat"])
            self.assertNotIn("calculation", [e["kind"] for e in job["events"]])

    def test_sidebar_excludes_history_bodies(self):
        self.store.create("x"*1000)
        self.assertEqual(set(self.store.summaries()[0]), {"goal","id","status"})
        self.assertEqual(len(self.store.summaries()[0]["goal"]), 100)
        self.assertEqual(len(self.store.list()[0]["goal"]), 1000)

    def test_signal_ignores_other_file_types(self):
        path = self.store.root / "queue.fifo"
        other = self.store.root / "untouched"
        other.write_text("unchanged")
        path.symlink_to(other)
        stop = threading.Event()
        stop.set()
        with listener(self.store.root, stop) as wait:
            notify(self.store.root)
            wait()
        self.assertEqual(other.read_text(), "unchanged")

    def test_warmup_never_sends_user_context(self):
        with patch("neuroos.macos_login.http.client.HTTPConnection") as client:
            conn = client.return_value
            conn.getresponse.return_value.status = 200
            conn.getresponse.return_value.read.return_value = b'{"done":true}'
            self.assertTrue(macos_login.preload(macos_login.DEFAULT_MODEL))
            self.assertEqual(json.loads(conn.request.call_args.args[2]),
                             {"model":macos_login.DEFAULT_MODEL,"messages":[],"stream":False,"keep_alive":"15m"})
            conn.request.side_effect = TimeoutError
            self.assertFalse(macos_login.preload(macos_login.DEFAULT_MODEL))
            self.assertEqual(conn.close.call_count, 2)

    def test_followup_keeps_streaming_only_after_direct_chat(self):
        for direct in (True, False):
            parent = self.store.create("First turn", direct_chat=direct)
            self.store.claim()
            self.store.update(parent["id"], "running", "answered", "Done", output="context")
            child = self.store.create("Explain recursion", "auto", parent_id=parent["id"], output_check="auto")
            self.assertEqual(child["direct_chat"], direct)
            self.assertEqual(self.store.conversation(child["id"], for_model=True)[0]["output"], "context")
            self.store.cancel(child["id"])

    def test_latency_breakdown_separates_partial_and_complete_answers(self):
        for index in range(2):
            job = self.store.create("private objective", direct_chat=True)
            self.store.claim()
            self.store.event(job["id"], "answer_delta", {"delta":"private text"})
            self.store.update(job["id"], "running", "failed" if index else "answered", "End")
            with self.store.connect() as db:
                db.execute("""UPDATE jobs SET created='2026-12-27T00:00:00+00:00',
                           updated='2026-12-27T00:00:03+00:00' WHERE id=?""", (job["id"],))
                db.execute("""UPDATE work_events SET at='2026-12-27T00:00:00.025+00:00'
                           WHERE job_id=? AND kind='running'""", (job["id"],))
                db.execute("""UPDATE work_events SET at=? WHERE job_id=? AND kind='answer_delta'""",
                           (f"2026-12-27T00:00:0{index+1}+00:00", job["id"]))
        metrics = self.store.metrics()["latency_ms"]
        self.assertEqual(metrics["queue_to_claim"]["median"], 25)
        self.assertEqual(metrics["chat_to_first_delta"], {"count":2, "median":1500, "p95":2000})
        self.assertEqual(metrics["chat_to_answer"]["count"], 1)
        self.assertIsNone(metrics["tools_to_delivery"]["median"])
        self.assertNotIn("private", json.dumps(metrics))

    def test_existing_workspace_migrates_queue_and_sidebar_indexes(self):
        first = self.store.create("first")
        self.store.create("second")
        with self.store.connect() as db:
            db.execute("DROP INDEX jobs_recent")
            db.execute("DROP INDEX jobs_claim")
        store = WorkStore(self.store.root)
        with store.connect() as db:
            for sql, index in [
                ("SELECT id FROM jobs ORDER BY created DESC LIMIT 50","jobs_recent"),
                ("SELECT * FROM jobs WHERE status='queued' ORDER BY created LIMIT 1","jobs_claim"),
            ]:
                plan = " ".join(r[3] for r in db.execute("EXPLAIN QUERY PLAN "+sql))
                self.assertIn(index, plan)
                self.assertNotIn("TEMP B-TREE", plan)
        self.assertEqual(store.claim()["id"], first["id"])
