"""Real repository snapshots with a controlled GitHub REST contract."""
import json
from pathlib import Path
import tempfile
import unittest
from neuroos.github_delivery import preview, publish
from neuroos.repository import Repository, digest
from neuroos.work_runtime import WorkRuntime
from neuroos.work_store import WorkStore
from neuroos_tests.test_repository import git
from neuroos_tests.test_work import ScriptedModel, calls, tool, finish


class Contract:
    def __init__(self, job, source, title):
        self.parent = git(source,"rev-parse","HEAD").decode().strip()
        self.before = git(source,"rev-parse","HEAD:hello.txt").decode().strip()
        self.after = git(source,"hash-object","hello.txt").decode().strip()
        self.branch = "floki/"+job
        self.title = title
        self.posts = []
        self.fault = None

    def request(self,method,url,headers,body):
        prefix = "https://api.github.com/repos/example/project/"
        assert url.startswith(prefix)
        assert headers["Authorization"] == "Bearer publish_only"
        path = url[len(prefix):]
        if method == "POST":
            self.posts.append((path,json.loads(body)))
            if path == self.fault:
                raise TimeoutError
            return {"git/trees":{"sha":"b"*40},"git/commits":{"sha":"c"*40},
                    "git/refs":{},"pulls":{"number":13}}[path]
        assert method == "GET"
        if path.startswith("git/ref/heads/"):
            base = path.endswith("/main")
            return {"ref":"refs/"+path[8:],"object":{"sha":("d"*40 if self.fault=="moved" else self.parent) if base else "c"*40}}
        if path == "git/commits/"+self.parent:
            return {"sha":self.parent,"tree":{"sha":"a"*40}}
        if path.startswith("git/trees/"):
            old = path.startswith("git/trees/"+"a"*40)
            sha = self.before if old else self.after
            if not old and self.fault=="unexpected":sha="f"*40
            return {"truncated":False,"tree":[{"path":"hello.txt","type":"blob","mode":"100644","sha":sha}]}
        if path == "git/commits/"+"c"*40:
            return {"sha":"c"*40,"parents":[{"sha":self.parent}],"tree":{"sha":"b"*40},"message":self.title}
        if path == "pulls/13":
            owner={"full_name":"example/project"}
            return {"number":13,"draft":self.fault!="not_draft","state":"open","title":self.title,
                    "base":{"ref":"main","sha":self.parent,"repo":owner},
                    "head":{"ref":self.branch,"sha":"c"*40,"repo":owner}}
        raise AssertionError(path)


class GitHubDeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        source=root/"source"
        source.mkdir()
        git(source,"init","-q")
        (source/"hello.txt").write_text("before\n")
        git(source,"add",".")
        git(source,"-c","user.name=Test","-c","user.email=test@example.invalid","commit","-qm","Initial")
        self.store=WorkStore(root/"work")
        self.job=self.store.create("Write a patch",repo_path=source)["id"]
        self.repo=Repository(self.store.repository_dir(self.job))
        self.repo.write("hello.txt",digest(b"before\n"),"after\n")
        model=ScriptedModel(calls(tool("repo_export_patch",name="change.patch")),finish)
        WorkRuntime(self.store,model).run(self.store.claim())
        (source/"hello.txt").write_text("after\n")
        self.params=(self.store,self.job,"example/project","main","Update greeting")
        self.contract=Contract(self.job,source,self.params[-1])
        self.review=preview(*self.params)
        self.approval=self.review["approval"]

    def send(self):
        return publish(*self.params,self.approval,"publish_only",transport=self.contract)

    def test_only_verified_draft_can_succeed(self):
        self.assertIn("+after",self.review["patch"])
        result=self.send()
        self.assertEqual(result["url"],"https://github.com/example/project/pull/13")
        self.assertTrue(result["draft"])
        self.assertEqual([k for k,_ in self.contract.posts],["git/trees","git/commits","git/refs","pulls"])
        self.assertEqual(self.contract.posts[0][1]["tree"][0]["content"],"after\n")
        self.assertEqual(self.contract.posts[-1][1]["draft"],True)
        self.assertNotIn("publish_only",json.dumps(self.store.get(self.job)))
        with self.assertRaises(ValueError):self.send()
        self.assertEqual(len(self.contract.posts),4)

    def test_review_covers_content_title_and_base(self):
        with self.assertRaises(ValueError):
            publish(*self.params[:-1],"Other title",self.approval,"publish_only",transport=self.contract)
        self.contract.fault="moved"
        with self.assertRaises(ValueError):self.send()
        self.repo.write("hello.txt",digest(b"after\n"),"changed")
        with self.assertRaises(ValueError):self.send()
        self.assertFalse(self.contract.posts)

    def test_unexpected_tree_prevents_branch_creation(self):
        self.contract.fault="unexpected"
        with self.assertRaises(RuntimeError):self.send()
        self.assertEqual(len(self.contract.posts),1)

    def test_provider_timeout_never_replays(self):
        self.contract.fault="git/refs"
        with self.assertRaises(RuntimeError):self.send()
        self.contract.fault=None
        with self.assertRaises(ValueError):self.send()
        self.assertEqual(len(self.contract.posts),3)
        self.assertEqual(self.store.get(self.job)["events"][-1]["kind"],"github_unconfirmed")

    def test_unverified_pull_request_not_reported_as_confirmed(self):
        self.contract.fault="not_draft"
        with self.assertRaises(RuntimeError):self.send()
        self.assertEqual(self.store.get(self.job)["events"][-1]["kind"],"github_unconfirmed")

    def test_deletion_cannot_remove_a_live_publication_log(self):
        with self.store.repository_guard(self.job):
            with self.assertRaisesRegex(ValueError, "in progress"):
                self.store.delete_job(self.job)
            with self.assertRaisesRegex(ValueError, "in progress"):
                self.send()
        self.assertFalse(self.contract.posts)
        self.store.delete_job(self.job)
