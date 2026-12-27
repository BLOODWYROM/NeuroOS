import tempfile
import unittest
from pathlib import Path

from neuroos.repository import Repository, digest
from neuroos.work_store import WorkStore
from neuroos.work_tools import Workspace
from neuroos_tests.test_repository import git


class ContinuityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = WorkStore(Path(tmp.name)/"jobs")
        self.root = Path(tmp.name)

    def complete(self, goal, answer="Done", **options):
        j = self.store.create(goal, **options)
        self.store.claim()
        self.store.update(j["id"],"running","answered","Finished",output=answer)
        return j["id"]

    def test_copy_real_repo_preserves_patch_baseline_and_parent(self):
        git(self.root,"init","-q")
        (self.root/"main.py").write_text("original")
        git(self.root,"add","main.py")
        git(self.root,"-c","user.name=Test","-c","user.email=test@example.invalid","commit","-qm","Initial")
        parent = self.complete("Revise",repo_path=self.root)
        original = Repository(self.store.repository_dir(parent))
        original.write("main.py",digest(b"original"),"one")
        original.write("src/a.py","new","added")
        child = self.complete("Revise again",parent_id=parent,continue_source=True)
        fork = Repository(self.store.repository_dir(child))
        self.assertEqual(original.fingerprint(),fork.fingerprint())
        self.assertEqual(fork.summary()["files"],2)
        fork.write("main.py",digest(b"one"),"two")
        self.assertIn(b"-original",fork.patch())
        self.assertIn(b"+two",fork.patch())
        self.assertEqual(original._read("main.py"),b"one")
        self.assertEqual((self.root/"main.py").read_bytes(),b"original")
        plain = self.complete("No copy",parent_id=child)
        self.assertIsNone(self.store.repository_dir(plain))

    def test_selected_revision_is_explicit_local_only_and_checked(self):
        first = self.complete("Write")
        file = Workspace(self.store.artifact_dir(first)).create("result.md",b"Just selected text")
        ref = dict(name=file["name"],sha256=file["sha256"])
        opts = dict(parent_id=first,reuse_files=[ref])
        child = self.complete("Revise",**opts)
        self.assertEqual(self.store.inputs(child)[0]["content"],b"Just selected text")
        for invalid in [dict(network_allowed=True),dict(mcp_allowed=True),dict(connected_provider="gmail"),
                        dict(external_model_allowed=True,requested_model="openai:remote"),
                        dict(reuse_files=[dict(ref,sha256="changed")]),dict(reuse_files=[ref,ref])]:
            with self.assertRaises(ValueError):
                self.store.create("Read",**{**opts,**invalid})

    def test_continuation_requires_offline_finished_parent(self):
        parent = self.complete("Build",new_project=True)
        for invalid in [dict(network_allowed=True),dict(direct_chat=True),dict(new_project=True),
                        dict(connector_allowed=True),dict(mcp_allowed=True)]:
            with self.assertRaises(ValueError):
                self.store.create("Edit",parent_id=parent,continue_source=True,**invalid)
        repo = Repository(self.store.repository_dir(parent))
        (repo.root/"working"/"link").symlink_to(self.root/"other")
        with self.assertRaises(ValueError):
            self.store.create("Edit",parent_id=parent,continue_source=True)
        self.assertEqual(len(list((self.store.root/"repositories").iterdir())),1)

    def test_history_search_and_compaction_beyond_first_page(self):
        parent=self.complete("Initial requirements","Use Python")
        for i in range(55):
            parent=self.complete("Step "+str(i),"Rarekeyword 100%" if i==1 else "x"*5000,parent_id=parent)
        final=self.store.create("Recover rarekeyword",parent_id=parent)
        self.assertEqual(self.store.history("RAREKEYWORD 100%")[0]["goal"],"Step 1")
        self.assertEqual(len(self.store.history("")),57)
        self.assertEqual(self.store.history("rarekeyword","different"),[])
        context=self.store.conversation(final["id"],for_model=True)
        self.assertLessEqual(len(context),9)
        self.assertEqual(context[0]["goal"],"Initial requirements")
        self.assertIn("Rarekeyword 100%",[x["output"] for x in context])
        self.assertEqual(context[-1]["goal"],"Step 54")
        self.assertEqual(len(self.store.conversation(final["id"])),6)
