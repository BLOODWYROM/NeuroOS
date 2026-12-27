"""Real encrypted backup, restoration and maintenance regression tests."""
import os
import tempfile
import unittest
from pathlib import Path
from neuroos.backup import backup, verify, restore
from neuroos.identity import IdentityStore
from neuroos.maintenance import maintenance_lock, service_guard
from neuroos.personal import PersonalStore
from neuroos.vault import Vault, create_key
from neuroos.work_store import WorkStore


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.key = self.root / "backup.key"
        create_key(self.key)
        self.archive = self.root / "backup.floki"

    def test_real_work_backup_and_restore_roundtrip(self):
        store = WorkStore(self.root / "work")
        job = store.create("confidential objective")
        store.claim()
        data = b"confidential attachment\x00\xff"
        (store.artifact_dir(job["id"]) / "report.bin").write_bytes(data)
        p = PersonalStore(store)
        self.assertEqual(backup(store.root, self.archive, self.key)["kind"], "work")
        self.assertEqual(self.archive.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(b"confidential", self.archive.read_bytes())
        self.assertEqual(verify(self.archive, self.key)["kind"], "work")
        target = self.root / "restored"
        restore(self.archive, target, self.key)
        recovered = WorkStore(target)
        self.assertEqual(recovered.get(job["id"])["status"], "interrupted")
        self.assertIsNone(recovered.get(job["id"])["pending"])
        self.assertEqual((recovered.artifact_dir(job["id"]) / "report.bin").read_bytes(), data)
        self.assertEqual(recovered.get(job["id"])["goal"], "confidential objective")
        with self.assertRaises(ValueError): restore(self.archive, target, self.key)
        with self.assertRaises(ValueError): backup(store.root, self.archive, self.key)

    def test_private_profile_excluded_from_restore(self):
        work=WorkStore(self.root/"work")
        profile=work.root/"private-sites"/"dedicated"
        profile.mkdir(parents=True,mode=0o700)
        (profile/"local-browser-data").write_text("test profile")
        backup(work.root,self.archive,self.key)
        restored=self.root/"restored"
        restore(self.archive,restored,self.key)
        self.assertFalse((restored/"private-sites").exists())
        self.assertTrue((restored/"work.sqlite3").is_file())

    def test_wrong_key_and_tamper_leave_no_target(self):
        store = WorkStore(self.root / "work")
        backup(store.root, self.archive, self.key)
        other = self.root / "other.key"; create_key(other)
        target = self.root / "restored"
        with self.assertRaisesRegex(ValueError, "authentication"):
            restore(self.archive, target, other)
        self.assertFalse(target.exists())
        data = bytearray(self.archive.read_bytes()); data[len(data)//2] ^= 1
        self.archive.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "authentication"):
            verify(self.archive, self.key)
        with self.assertRaises(ValueError):
            restore(self.archive, target, self.key)
        self.assertFalse(target.exists())

    def test_backup_refuses_active_service_and_symlinks(self):
        store = WorkStore(self.root / "work")
        with service_guard(store.root):
            with self.assertRaises(RuntimeError): backup(store.root, self.archive, self.key)
        job = store.create("backup")
        (store.artifact_dir(job["id"]) / "link").symlink_to(self.key)
        with self.assertRaisesRegex(ValueError, "symbolic"):
            backup(store.root, self.archive, self.key)
        self.assertFalse(self.archive.exists())

    def test_hosted_backup_revokes_sessions_pending_oauth_and_jobs(self):
        identity = IdentityStore(self.root / "hosted", "https://floki.example")
        uid = identity.provision("alice", "correct-password-123")
        session = identity.login("alice", "correct-password-123", "127.0.0.1")
        work, personal = identity.workspace(uid)
        job = work.create("private queued work")
        vaultkey = self.root / "vault.key"; create_key(vaultkey)
        vault = Vault(work.root, vaultkey)
        vault.save("state-abc", {"secret": "pending"})
        vault.save("google", {"token": "refresh-token"})
        with service_guard(work.root):
            with self.assertRaises(RuntimeError): backup(identity.root, self.archive, self.key)
        backup(identity.root, self.archive, self.key)
        restored = self.root / "new-hosted"
        restore(self.archive, restored, self.key)
        recovered = IdentityStore(restored, "https://floki.example")
        self.assertIsNone(recovered.resolve(session))
        self.assertIsNotNone(recovered.login("alice", "correct-password-123", "127.0.0.1"))
        recovered_work, _ = recovered.workspace(uid)
        self.assertEqual(recovered_work.get(job["id"])["status"], "interrupted")
        recovered_vault = Vault(recovered_work.root, vaultkey)
        self.assertIsNone(recovered_vault.read("state-abc"))
        self.assertEqual(recovered_vault.read("google"), {"token": "refresh-token"})

    def test_recovery_marker_blocks_backup_and_permissions_are_required(self):
        store = WorkStore(self.root / "work")
        for name in ("browser-recovery","computer-recovery","sandbox-recovery"):
            marker = store.root / name / "job" / "neuroos-test.json"
            marker.parent.mkdir(parents=True)
            marker.write_text("{}")
            with self.assertRaisesRegex(RuntimeError, "Unconfirmed"):
                backup(store.root,self.archive,self.key)
            marker.unlink()
        self.key.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "private"):
            backup(store.root, self.archive, self.key)

    def test_restore_drill_reopens_workspaces_and_never_starts_live_work(self):
        import base64, contextlib, io, json
        from neuroos.cli import main
        hosted=IdentityStore(self.root/"hosted","https://floki.example")
        alice=hosted.provision("alice","correct-password-123","admin")
        hosted.provision("bob","different-password-123")
        hosted.set_enabled("bob",False)
        session=hosted.login("alice","correct-password-123","127.0.0.1")
        work,personal=hosted.workspace(alice)
        agent=personal.save_agent("Receipt checker","Check receipts")
        personal.create_schedule(agent["id"],"Review","medium",900)
        personal.create_trigger(agent["id"],"Review","medium")
        j=work.create("keep private",attachments=[{"name":"file.txt","base64":base64.b64encode(b"private").decode()}])
        work.claim()
        work.update(j["id"],"running","awaiting_approval","Review",pending={"id":"exact"})
        backup(hosted.root,self.archive,self.key)
        scratch=self.root/"scratch"
        scratch.mkdir(mode=0o700)
        output=io.StringIO()
        with contextlib.redirect_stdout(output):
            rc=main(["restore-drill","--input",str(self.archive),"--key",str(self.key),"--scratch",str(scratch)])
        stats=json.loads(output.getvalue())
        self.assertEqual(rc,0)
        self.assertTrue(stats["recovery_verified"])
        self.assertEqual((stats["workspaces"],stats["interrupted"],stats["verified_attachments"]),(2,1,1))
        self.assertNotIn("private",output.getvalue())
        self.assertNotIn("alice",output.getvalue())
        self.assertEqual(list(scratch.iterdir()),[])
        self.assertIsNotNone(hosted.resolve(session))
        self.assertEqual(work.get(j["id"])["pending"]["id"],"exact")

    def test_restore_drill_rejects_stale_input_digest_and_cleans_up(self):
        from neuroos.backup import restore_drill
        work=WorkStore(self.root/"work")
        work.create("bad input",attachments=[{"name":"file.txt","base64":"YQ=="}])
        with work.connect() as db:
            db.execute("UPDATE work_inputs SET sha256='bad'")
        backup(work.root,self.archive,self.key)
        scratch=self.root/"scratch"
        scratch.mkdir(mode=0o700)
        with self.assertRaisesRegex(ValueError,"digest"):
            restore_drill(self.archive,scratch,self.key)
        self.assertEqual(list(scratch.iterdir()),[])
        scratch.chmod(0o755)
        with self.assertRaisesRegex(ValueError,"private"):
            restore_drill(self.archive,scratch,self.key)
