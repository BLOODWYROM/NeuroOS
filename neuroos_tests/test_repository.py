"""Real Git snapshots, isolated edits and patch verification; OCI runtime gated on Docker."""
from __future__ import annotations
import http.client
import json
import io
import zipfile
import os
import re
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from neuroos.repository import Repository, digest, source_path
from neuroos.sandbox import DockerConfig, DockerSandbox
from neuroos.server import make_server
from neuroos.work_runtime import WorkRuntime
from neuroos.work_store import WorkStore
from neuroos.work_tools import Workspace, schemas, validate_call
from neuroos_tests.test_work import ScriptedModel, calls, tool

IMAGE = "sha256:" + "a" * 64


def git(repo, *args, input=None):
    return subprocess.run(["git", "-C", str(repo), *args], input=input, check=True,
                          capture_output=True).stdout


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repo = self.root / "original"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.name", "Test")
        git(self.repo, "config", "user.email", "test@example.invalid")
        (self.repo / "src").mkdir()
        (self.repo / "src" / "math.py").write_text("def value():\n    return 1\n")
        (self.repo / "README.md").write_text("project")
        (self.repo / "index.html").write_text("<h1>Offline preview</h1>")
        (self.repo / ".env").write_text("TEST_ONLY=not-a-secret")
        (self.repo / "linked").symlink_to("README.md")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "fixture")
        (self.repo / "untracked.txt").write_text("not included")
        (self.repo / "README.md").write_text("uncommitted")
        self.store = WorkStore(self.root / "work")

    def tearDown(self):
        self.temp.cleanup()

    def create(self, approve=False):
        job = self.store.create("Inspect, change, and export patch", "medium", approve, repo_path=self.repo)
        return job, Repository(self.store.repository_dir(job["id"]))

    def test_snapshot_exact_committed_source_and_exclusions(self):
        job, repo = self.create()
        self.assertEqual(repo.read("README.md", 1, 1)["content"], "project")
        self.assertEqual(repo.summary()["files"], 3)
        self.assertEqual(repo.summary()["excluded_count"], 2)
        self.assertNotIn("untracked.txt", repo.names())
        self.assertNotIn(".env", repo.names())
        self.assertNotIn("linked", repo.names())
        self.assertEqual(repo.summary()["commit"], git(self.repo, "rev-parse", "HEAD").decode().strip())

    def test_revision_checks_and_patch_applies_to_clean_checkout(self):
        job, repo = self.create()
        original = repo.read("src/math.py", 1, 2)
        with self.assertRaises(ValueError):
            repo.write("src/math.py", "stale", "invalid")
        repo.write("src/math.py", original["sha256"], "def value():\n    return 2")
        repo.write("new.txt", "new", "new line")
        repo.write("empty.txt", "new", "")
        patch_bytes = repo.patch()
        clone = self.root / "clean"
        git(self.root, "clone", "-q", str(self.repo), str(clone))
        git(clone, "apply", "--check", "-", input=patch_bytes)
        git(clone, "apply", "-", input=patch_bytes)
        self.assertEqual((clone / "src/math.py").read_text(), "def value():\n    return 2")
        self.assertEqual((clone / "new.txt").read_text(), "new line")
        self.assertEqual((clone / "empty.txt").read_text(), "")
        self.assertEqual((self.repo / "src/math.py").read_text(), original["content"])
        self.assertEqual((self.repo / "README.md").read_text(), "uncommitted")

    def test_paths_and_symlinks_rejected(self):
        _, repo = self.create()
        for name in ("../other", "src/../../x", "/etc/passwd", ".git/config", "src/.env", "private.pem", "src\\bad"):
            with self.assertRaises(ValueError):
                source_path(name)
        (repo.root / "working" / "bad").symlink_to(self.repo, target_is_directory=True)
        with self.assertRaises(ValueError):
            repo.read("bad/README.md",1,1)
        with self.assertRaises(ValueError):
            repo.write("bad/README.md","new","no")

    def test_runtime_inspects_before_edit_and_delivers_patch(self):
        job, repo = self.create()
        sha = digest(b"def value():\n    return 1\n")
        def final(job, context):
            latest = [e["seq"] for e in context["observations_untrusted"] if e["tool"] == "repo_export_patch" and e["ok"]]
            return {"kind":"answer", "text":"Patch created", "evidence":latest}
        model = ScriptedModel(
            calls(tool("repo_write", path="src/math.py", expected_sha=sha, content="no inspection")),
            calls(tool("repo_tree", prefix="")),
            calls(tool("repo_read", path="src/math.py", start_line=1, end_line=2)),
            calls(tool("repo_write", path="src/math.py", expected_sha=sha, content="def value():\n    return 2\n")),
            calls(tool("repo_export_patch", name="change.patch")), final)
        WorkRuntime(self.store, model).run(self.store.claim())
        result = self.store.get(job["id"])
        self.assertEqual(result["status"], "delivered")
        self.assertTrue(any(e["kind"] == "invalid_decision" for e in result["events"]))
        self.assertEqual(repo.read("src/math.py",1,2)["content"],"def value():\n    return 2\n")
        ws = Workspace(self.store.artifact_dir(job["id"]))
        self.assertIn(b"+    return 2",ws.read("change.patch"))
        self.assertFalse((self.repo/"new.txt").exists())

    def test_targeted_edit_preserves_unobserved_lines(self):
        j, repo = self.create()
        sha = digest(b"def value():\n    return 1\n")
        def finish(job, context):
            ids = [e["seq"] for e in context["observations_untrusted"] if e["tool"] == "repo_edit" and e["ok"]]
            return {"kind":"answer","text":"Edited","evidence":ids}
        WorkRuntime(self.store, ScriptedModel(
            calls(tool("repo_tree",prefix="src")),
            calls(tool("repo_read",path="src/math.py",start_line=2,end_line=2)),
            calls(tool("repo_write",path="src/math.py",expected_sha=sha,content="return 2")),
            calls(tool("repo_edit",path="src/math.py",expected_sha=sha,old_text="return 1",new_text="return 2")),finish
        )).run(self.store.claim())
        self.assertEqual(self.store.get(j["id"])["status"],"delivered")
        self.assertEqual(repo.read("src/math.py",1,2)["content"],"def value():\n    return 2\n")
        self.assertTrue(any(e["kind"]=="invalid_decision" for e in self.store.get(j["id"])["events"]))

    def test_new_project_zip_export(self):
        j = self.store.create("Build a new static app", "medium", False, new_project=True)
        def finish(job, context):
            ids = [e["seq"] for e in context["observations_untrusted"] if e["tool"] == "repo_export_zip" and e["ok"]]
            return {"kind":"answer","text":"ZIP created","evidence":ids}
        WorkRuntime(self.store, ScriptedModel(
            calls(tool("repo_tree",prefix="")),
            calls(tool("repo_write",path="index.html",expected_sha="new",content="<h1>App</h1>")),
            calls(tool("repo_export_zip",name="app.zip")),finish)).run(self.store.claim())
        self.assertEqual(self.store.get(j["id"])["status"],"delivered")
        data = Workspace(self.store.artifact_dir(j["id"])).read("app.zip")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertEqual(archive.namelist(),["index.html"])
            self.assertEqual(archive.read("index.html"),b"<h1>App</h1>")

    def test_no_repo_no_sandbox_advertised(self):
        j = self.store.create("normal")
        ws = Workspace(self.store.artifact_dir(j["id"]))
        names = [t["name"] for t in schemas(ws)]
        self.assertNotIn("repo_tree", names)
        self.assertNotIn("sandbox_run", names)
        with self.assertRaises(ValueError):
            validate_call(tool("repo_tree",prefix=""), ws)
        _, repo = self.create()
        ws.repository = repo
        self.assertIn("repo_tree", [t["name"] for t in schemas(ws)])
        self.assertNotIn("sandbox_run", [t["name"] for t in schemas(ws)])

    def test_sandbox_exact_approval_even_without_approve_writes_and_stale_snapshot(self):
        job, repo = self.create()
        model = ScriptedModel(calls(tool("sandbox_run", argv=["python","--version"], timeout=10)))
        runtime = WorkRuntime(self.store, model, DockerConfig(IMAGE))
        runtime.run(self.store.claim())
        pending = self.store.get(job["id"])
        self.assertEqual(pending["status"], "awaiting_approval")
        self.assertEqual(pending["pending"]["call"]["tool"], "sandbox_run")
        self.store.decide(job["id"],True,pending["pending"]["id"])
        repo.write("extra.py","new","x=1")
        runtime.run(self.store.claim())
        final = self.store.get(job["id"])
        self.assertEqual(final["status"],"failed")
        self.assertFalse(any(e["kind"]=="dispatch" for e in final["events"]))

    def test_command_failure_is_not_verified(self):
        job, repo = self.create()
        config = DockerConfig(IMAGE)
        model = ScriptedModel(calls(tool("sandbox_run", argv=["python","test.py"], timeout=10)))
        WorkRuntime(self.store,model,config).run(self.store.claim())
        approval = self.store.get(job["id"])["pending"]
        self.store.decide(job["id"],True,approval["id"])
        # Only the Docker transport is mocked here, not production or repository tools.
        with patch.object(DockerSandbox,"run",return_value={"exit_code":1,"output":"test failed","truncated":False,
                     "timed_out":False,"cancelled":False,"duration_ms":10}):
            WorkRuntime(self.store,ScriptedModel({"kind":"blocked","text":"Tests failed"}),config).run(self.store.claim())
        final = self.store.get(job["id"])
        self.assertEqual(final["status"],"blocked")
        receipt = next(e for e in final["events"] if e["kind"]=="receipt")
        self.assertFalse(receipt["ok"])
        self.assertEqual(receipt["result"]["exit_code"],1)

    def test_http_repo_requires_explicit_opt_in_and_no_path_input(self):
        server, controller = make_server(0,":memory:",str(self.store.root),str(self.repo))
        thread = threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        def req(method,path,data=None,headers=None):
            c=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=15)
            try:
                c.request(method,path,json.dumps(data) if data is not None else None,headers or {})
                r=c.getresponse();return r.status,r.read()
            finally:c.close()
        try:
            _,html=req("GET","/")
            token=re.search(rb'name="neuroos-token" content="([^"]+)"',html).group(1).decode()
            hdr={"X-NeuroOS-Token":token,"Content-Type":"application/json","Origin":f"http://127.0.0.1:{server.server_port}"}
            body={"goal":"Inspect code","effort":"medium","approve_writes":False}
            status,raw=req("POST","/api/work/jobs",body,hdr)
            self.assertEqual(status,201)
            self.assertIsNone(self.store.repository_dir(json.loads(raw)["id"]))
            status,raw=req("POST","/api/work/jobs",{**body,"include_repository":True},hdr)
            self.assertEqual(status,201)
            self.assertIsNotNone(self.store.repository_dir(json.loads(raw)["id"]))
            self.assertEqual(req("POST","/api/work/jobs",{**body,"repo_path":"/etc"},hdr)[0],400)
        finally:
            server.shutdown();server.server_close();thread.join();controller.memory.close()


class SandboxTests(unittest.TestCase):
    def test_command_isolation_flags_and_no_host_shell(self):
        sandbox = DockerSandbox(DockerConfig(IMAGE,"/var/run/docker.sock"))
        args = ["python","-c","print('a; rm -rf /')"]
        command = sandbox.command("neuroos-test",args)
        for flag in ("--network","--read-only","--cap-drop","--security-opt","--pids-limit","--memory","--tmpfs","--user","--pull"):
            self.assertIn(flag,command)
        self.assertIn("none",command)
        self.assertNotIn("--privileged",command)
        self.assertNotIn("--mount",command)
        self.assertNotIn("-v",command)
        self.assertEqual(command[-3:],args)
        self.assertEqual(command[command.index("--pull")+1],"never")

    def test_cold_create_has_separate_deadline_without_replaying(self):
        sandbox=DockerSandbox(DockerConfig(IMAGE))
        command=sandbox.command("neuroos-test",["python","probe.py"],3)
        with patch("neuroos.sandbox.subprocess.Popen") as spawn, patch(
                "neuroos.sandbox.time.monotonic",side_effect=[0,0,15]):
            proc=spawn.return_value
            proc.wait.side_effect=[subprocess.TimeoutExpired("create",0.25),0]
            proc.poll.return_value=0
            sandbox.create_stopped(command)
            spawn.assert_called_once()
            self.assertIn("3s",command)
            proc.kill.assert_not_called()

    def test_cancel_during_create_cleans_up_without_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            sandbox=DockerSandbox(DockerConfig(IMAGE),recovery_dir=Path(tmp))
            with patch.object(sandbox,"preflight"), patch.object(sandbox,"_remove") as cleanup, patch.object(
                    sandbox,"cancelled",side_effect=[False,False,True]), patch("neuroos.sandbox.subprocess.Popen") as spawn:
                proc=spawn.return_value
                proc.poll.return_value=None
                with self.assertRaisesRegex(RuntimeError,"cancelled during"):
                    sandbox.run(b"",["python","probe.py"],3)
                self.assertEqual(spawn.call_count,1)
                proc.kill.assert_called_once()
                cleanup.assert_called_once()
                self.assertEqual(list(Path(tmp).iterdir()),[])

    def test_create_deadline_never_starts_a_container(self):
        sandbox=DockerSandbox(DockerConfig(IMAGE))
        command=sandbox.command("neuroos-test",["python","probe.py"],3)
        with patch("neuroos.sandbox.subprocess.Popen") as spawn, patch(
                "neuroos.sandbox.time.monotonic",side_effect=[0,46]):
            spawn.return_value.poll.return_value=None
            with self.assertRaisesRegex(RuntimeError,"timed out before dispatch"):
                sandbox.create_stopped(command)
            spawn.return_value.kill.assert_called_once()
            self.assertEqual(spawn.call_count,1)
        with self.assertRaises(ValueError):
            sandbox.create_stopped([*sandbox.config.cli(),"start","example"])

    def test_invalid_config_and_unavailable_runtime_fail_closed(self):
        for value in ("python:latest","https://registry/image","sha256:bad","python:latest@"+IMAGE,"--flag@"+IMAGE,"python@sha256:bad"):
            with self.assertRaises(ValueError):
                DockerConfig(value)
        sandbox = DockerSandbox(DockerConfig(IMAGE,"/not-a-real-socket"))
        with self.assertRaises(RuntimeError):
            sandbox.run(b"",["python","--version"],5)
        with self.assertRaises(ValueError):
            sandbox.run(b"",["x"],121)

    def test_repository_digest_preflight_checks_identity_and_volume_policy(self):
        ref="localhost:5000/floki-test@"+IMAGE
        sandbox=DockerSandbox(DockerConfig(ref))
        self.assertIn(ref,sandbox.command("test",["python","--version"]))
        for payload,valid in (
            ({"Id":IMAGE,"RepoDigests":[ref],"Config":{"Volumes":None}},True),
            ({"Id":IMAGE,"RepoDigests":[],"Config":{"Volumes":None}},False),
            ({"Id":IMAGE,"RepoDigests":[ref],"Config":{"Volumes":{"/data":{}}}},False),
            ({"Id":"bad","RepoDigests":[ref],"Config":{}},False),
            ({"Id":IMAGE,"RepoDigests":[ref]},False),
        ):
            with patch("neuroos.sandbox.shutil.which",return_value="/usr/bin/docker"), patch("neuroos.sandbox.Path.is_socket",return_value=True), patch("neuroos.sandbox.subprocess.run",return_value=subprocess.CompletedProcess([],0,json.dumps(payload).encode())) as run:
                if valid:
                    sandbox.preflight()
                    self.assertEqual(run.call_args.args[0][-1],ref)
                else:
                    with self.assertRaises(RuntimeError):
                        sandbox.preflight()

    def test_cleanup_registry_prevents_more_execution_and_recovers_exact_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            config=DockerConfig(IMAGE)
            sandbox=DockerSandbox(config,recovery_dir=Path(tmp))
            name="neuroos-"+"a"*32
            marker=sandbox._record(name)
            self.assertTrue(marker.exists())
            with self.assertRaises(RuntimeError):
                sandbox._record("neuroos-"+"b"*32)
            with patch.object(sandbox,"_remove") as remove:
                sandbox.recover()
                remove.assert_called_once_with(name)
            self.assertFalse(marker.exists())

    @unittest.skipUnless(os.environ.get("NEUROOS_TEST_SANDBOX_IMAGE"),"Requires actual local OCI image and daemon")
    def test_real_oci_execution(self):
        import io, tarfile
        stream=io.BytesIO()
        with tarfile.open(fileobj=stream,mode="w") as tar:
            data=b"print('sandbox-only')\n"
            info=tarfile.TarInfo("probe.py");info.size=len(data)
            tar.addfile(info,io.BytesIO(data))
        sandbox=DockerSandbox(DockerConfig(os.environ["NEUROOS_TEST_SANDBOX_IMAGE"],
                               os.environ.get("NEUROOS_TEST_DOCKER_SOCKET","/var/run/docker.sock")))
        result=sandbox.run(stream.getvalue(),["python","probe.py"],30)
        self.assertEqual(result["exit_code"],0,result)
        self.assertIn("sandbox-only",result["output"])
        unable=sandbox.run(stream.getvalue(),["python","-c","import sys; sys.exit(3)"],30)
        self.assertEqual(unable["exit_code"],3)
