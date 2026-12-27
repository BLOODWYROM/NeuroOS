import concurrent.futures
import contextlib
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path

from neuroos.cli import main
from neuroos.identity import IdentityStore
from neuroos.release_check import _accounts, _tls
from neuroos.work_store import WorkStore
from neuroos_tests.test_identity import certificate


class ReleaseCheckTests(unittest.TestCase):
    def test_real_certificate_key_and_subject_checks(self):
        with tempfile.TemporaryDirectory() as d:
            cert,key=certificate(Path(d))
            key.chmod(0o600)
            self.assertGreaterEqual(_tls("https://127.0.0.1",cert,key,0)["days_remaining"],0)
            with self.assertRaises(ValueError):
                _tls("https://wrong.example",cert,key,0)
            with self.assertRaises(ValueError):
                _tls("https://127.0.0.1",cert,key,7)
            key.chmod(0o644)
            with self.assertRaises(ValueError):
                _tls("https://127.0.0.1",cert,key,0)

    def test_read_only_account_verification_and_missing_worker(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            identity=IdentityStore(root,"https://127.0.0.1")
            with self.assertRaises(ValueError):_accounts(root,False)
            uid=identity.provision("admin","password for admin","admin")
            self.assertEqual(_accounts(root,False),{"enabled_accounts":1,"online_workers":0})
            before=identity.workspace(uid)[0].path.stat().st_mtime_ns
            with self.assertRaises(ValueError):_accounts(root,True)
            self.assertEqual(identity.workspace(uid)[0].path.stat().st_mtime_ns,before)

    def test_required_images_policy_and_model_must_match_actual_worker(self):
        import fcntl, time
        from neuroos.operations import worker_status
        from neuroos.repository import digest
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            identity=IdentityStore(root,"https://127.0.0.1")
            uid=identity.provision("admin","password for admin","admin")
            work=identity.workspace_path(uid)
            policy=root/"policy.json"
            policy.write_text('{"defaultAction":"SCMP_ACT_ERRNO","syscalls":[]}')
            config=dict(default_model="local",model_port=11434,direct_stream=True,
                        browser=True,research=True,browser_image="browser-image",
                        browser_policy=digest(policy.read_bytes()),sandbox=True,
                        sandbox_image="code-image",heartbeat=time.time())
            requested=dict(model="local",browser_image="browser-image",sandbox_image="code-image",
                           browser_seccomp=policy)
            with (work/"worker.lock").open("a") as lock:
                fcntl.flock(lock,fcntl.LOCK_EX)
                (work/"worker.json").write_text(json.dumps(config))
                self.assertEqual(_accounts(root,True,**requested)["online_workers"],1)
                public=worker_status(work)["capabilities"]
                for name in ("default_model","model_port","browser_policy","browser_image","sandbox_image"):
                    self.assertNotIn(name,public)
                for key in ("model","port","browser_image","sandbox_image","vision_model"):
                    with self.subTest(key=key),self.assertRaises(ValueError):
                        _accounts(root,True,**{**requested,key:"other"})
                policy.write_text("{}")
                with self.assertRaises(ValueError):
                    _accounts(root,True,**requested)

    def test_preflight_reports_blockers_without_creating_data_or_leaking_paths(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"not-provisioned"
            output=io.StringIO()
            with contextlib.redirect_stdout(output):
                rc=main(["release-check","--root",str(root),"--origin","https://localhost",
                         "--cert",str(root/"cert"),"--key",str(root/"key"),
                         "--model","not-installed","--port","1"])
            report=json.loads(output.getvalue())
            self.assertEqual(rc,1)
            self.assertFalse(report["production_certified"])
            self.assertFalse(report["staging_prerequisites_passed"])
            self.assertEqual(report["checks"]["private_storage"]["status"],"blocked")
            self.assertEqual(report["checks"]["code_sandbox"]["status"],"blocked")
            self.assertEqual(report["checks"]["optional_oauth_configuration"]["status"],"not_configured")
            self.assertNotIn(str(root),output.getvalue())
            self.assertFalse(root.exists())


class QueueContentionTests(unittest.TestCase):
    def test_concurrent_admission_and_claims_across_two_tenants(self):
        # Real databases and simultaneous threads, not an LLM/load simulation.
        # Each tenant independently enforces the active limit; claim CAS prevents
        # duplicate running events under contention.
        with tempfile.TemporaryDirectory() as d:
            stores=[WorkStore(Path(d)/str(i)) for i in range(2)]
            def create(task):
                tenant,i=task
                try:
                    return (tenant,stores[tenant].create("synthetic objective "+str(i))["id"])
                except RuntimeError as exc:
                    if str(exc)!="Active queue is full":raise
                    return None
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                results=list(pool.map(create,[(t,i) for i in range(60) for t in range(2)]))
            expected=[{x[1] for x in results if x is not None and x[0]==t} for t in range(2)]
            self.assertEqual([len(s) for s in expected],[50,50])
            barrier=threading.Barrier(8)
            def drain(tenant):
                barrier.wait(timeout=10)
                claimed=[]
                while True:
                    item=stores[tenant].claim()
                    if not item:break
                    claimed.append(item["id"])
                    # Cancel the synthetic claim instead of reporting fake work.
                    if not stores[tenant].update(item["id"],"running","cancelled","Contention check"):
                        raise AssertionError("Claim changed unexpectedly")
                return tenant,claimed
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                results=list(pool.map(drain,[0,1]*4))
            for tenant,store in enumerate(stores):
                actual=[i for t,ids in results if t==tenant for i in ids]
                self.assertEqual(len(actual),50)
                self.assertEqual(set(actual),expected[tenant])
                self.assertFalse(set(actual)&expected[1-tenant])
                with store.connect() as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM work_events WHERE kind='running'").fetchone()[0],50)
                    self.assertEqual(db.execute("SELECT count(*) FROM jobs WHERE status='cancelled'").fetchone()[0],50)
                    self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")

class WorkspaceQuarantineTests(unittest.TestCase):
    def test_disable_blocks_stale_worker_and_request_and_does_not_replay(self):
        from neuroos.personal import PersonalStore
        with tempfile.TemporaryDirectory() as d:
            identity=IdentityStore(d,"https://127.0.0.1")
            uid=identity.provision("member","password for member")
            store,personal=identity.workspace(uid)
            agent=personal.save_agent("Assistant","Synthetic instructions")
            schedule=personal.create_schedule(agent["id"],"Scheduled objective","medium",900)
            trigger=personal.create_trigger(agent["id"],"Triggered objective","medium")
            running=store.create("running")["id"]
            self.assertEqual(store.claim()["id"],running)
            awaiting=store.create("awaiting approval")["id"]
            self.assertEqual(store.claim()["id"],awaiting)
            store.update(awaiting,"running","awaiting_approval","Review",pending={"id":"approval","approved":False})
            queued=store.create("queued")["id"]
            token=identity.login("member","password for member","127.0.0.1")
            # Independent process reference simulates a cached, previously
            # authenticated HTTP handler or an already-started worker.
            stale=WorkStore(store.root)
            stale_personal=PersonalStore(stale)
            identity.set_enabled("member",False)
            self.assertIsNone(identity.resolve(token))
            self.assertIsNone(stale.claim())
            self.assertIsNone(WorkStore(store.root).claim())
            self.assertEqual(stale.get(running)["status"],"cancel_requested")
            self.assertEqual(stale.get(queued)["status"],"cancelled")
            self.assertEqual(stale.get(awaiting)["status"],"cancelled")
            self.assertIsNone(stale.get(awaiting)["pending"])
            with self.assertRaises(ValueError):stale.create("late request")
            with self.assertRaises(ValueError):stale.decide(awaiting,True,"approval")
            with self.assertRaises(ValueError):stale_personal.set_schedule(schedule["id"],True)
            with self.assertRaises(PermissionError):stale_personal.fire_trigger(trigger["id"],trigger["token"],"late-event")
            self.assertEqual(stale_personal.enqueue_due(10**12),[])
            identity.set_enabled("member",True)
            self.assertIsNone(stale.claim())
            self.assertEqual(stale_personal.enqueue_due(10**12),[])
            with self.assertRaises(PermissionError):stale_personal.fire_trigger(trigger["id"],trigger["token"],"late-event")
            self.assertEqual(stale.create("fresh explicit objective")["status"],"queued")
