from pathlib import Path
import tempfile
import unittest

from neuroos.git_delivery import export_branch
from neuroos.repository import Repository, digest
from neuroos.work_store import WorkStore
from neuroos.work_runtime import WorkRuntime
from neuroos.work_tools import Workspace
from neuroos_tests.test_repository import git
from neuroos_tests.test_work import ScriptedModel, calls, tool, finish


class BranchDeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.store=WorkStore(self.root/"jobs")
        self.args={"name":"feature.bundle","branch":"update","message":"Update app"}

    def test_approved_export_can_be_cloned_without_original_repository(self):
        source=self.root/"source"
        source.mkdir()
        git(source,"init","-q")
        (source/"index.html").write_text("Old")
        (source/".env").write_text("excluded")
        git(source,"add",".")
        git(source,"-c","user.name=Test","-c","user.email=test@example.invalid","commit","-qm","Initial")
        job=self.store.create("Export edits to branch",repo_path=source)
        repo=Repository(self.store.repository_dir(job["id"]))
        repo.write("index.html",digest(b"Old"),"New")
        repo.write("src/app.js","new","console.log(42)")
        model=ScriptedModel(calls(tool("repo_tree",prefix="")),calls(tool("repo_export_branch",**self.args)),finish)
        WorkRuntime(self.store,model).run(self.store.claim())
        pending=self.store.get(job["id"])["pending"]
        self.assertEqual(pending["workspace_fingerprint"],repo.fingerprint())
        self.store.decide(job["id"],True,pending["id"])
        WorkRuntime(self.store,model).run(self.store.claim())
        result=self.store.get(job["id"])
        self.assertEqual(result["status"],"delivered",result["events"])
        bundle=self.store.artifact_dir(job["id"])/"feature.bundle"
        git(self.root,"clone","-q","-b","floki/update",str(bundle),"copy")
        self.assertEqual(git(self.root/"copy","show","HEAD:index.html"),b"New")
        self.assertEqual(git(self.root/"copy","show","HEAD~1:index.html"),b"Old")
        self.assertEqual(git(self.root/"copy","show","HEAD:src/app.js"),b"console.log(42)")
        self.assertFalse((self.root/"copy"/".env").exists())
        self.assertEqual((source/"index.html").read_text(),"Old")
        self.assertEqual(git(source,"status","--porcelain"),b"")

    def test_empty_project_and_invalid_names(self):
        j=self.store.create("New project",new_project=True)
        ws=Workspace(self.store.artifact_dir(j["id"]),Repository(self.store.repository_dir(j["id"])))
        with self.assertRaises(ValueError):
            export_branch(ws,self.args)
        ws.repository.write("test.txt","new","line\nmore")
        for wrong in [dict(branch="../test"),dict(branch="-invalid"),dict(message="first\nsecond"),dict(name="a.py")]:
            with self.assertRaises(ValueError):
                export_branch(ws,{**self.args,**wrong})
        result=export_branch(ws,self.args)
        self.assertEqual(result["branch"],"floki/update")
        self.assertTrue(ws.read("feature.bundle").startswith(b"# v"))
