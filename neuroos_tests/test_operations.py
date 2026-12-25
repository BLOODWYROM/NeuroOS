import json
import tempfile
import time
import unittest
from pathlib import Path
from neuroos.operations import worker_status
from neuroos.work_store import WorkStore


class OperationsTests(unittest.TestCase):
    def test_real_lock_and_heartbeat_distinguish_unresponsive_workers(self):
        import fcntl
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            self.assertEqual(worker_status(root)["state"],"offline")
            with (root/"worker.lock").open("a") as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                self.assertEqual(worker_status(root)["state"],"starting")
                (root/"worker.json").write_text(json.dumps({"heartbeat":time.time(),"models":["local"],"private":"not exposed"}))
                status=worker_status(root)
                self.assertEqual(status["state"],"online")
                self.assertNotIn("private",status["capabilities"])
                (root/"worker.json").write_text(json.dumps({"heartbeat":time.time()-50}))
                self.assertEqual(worker_status(root)["state"],"unresponsive")
            self.assertEqual(worker_status(root)["state"],"offline")

    def test_notification_cursor_is_durable_and_cannot_ack_newer_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            work=WorkStore(tmp)
            a=work.create("first");work.cancel(a["id"])
            event=work.notifications()["items"][0]
            b=work.create("second");work.cancel(b["id"])
            result=work.read_notifications(event["seq"],through=True)
            self.assertEqual(result["unread"],1)
            self.assertEqual(WorkStore(tmp).notifications()["unread"],1)
            with self.assertRaises(ValueError):work.read_notifications(2**63-1,through=True)
            work.delete_job(a["id"])
            self.assertEqual(len(work.notifications()["items"]),1)
