from pathlib import Path
import plistlib
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

from neuroos import macos_login as login


class LoginTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "Library" / "LaunchAgents" / "Floki.plist"
        change = patch.object(login, "PLIST", path)
        change.start()
        self.addCleanup(change.stop)
        self.config = login.definition(login.ROOT, "/Floki Mac/.venv/bin/python",
                                       "/path with spaces/ollama", login.DEFAULT_MODEL)

    def test_roundtrip_private_plist_and_no_shell(self):
        login.save(login.PLIST, self.config)
        self.assertEqual(login.current(login.PLIST), self.config)
        self.assertEqual(stat.S_IMODE(login.PLIST.stat().st_mode), 0o600)
        config = plistlib.loads(login.PLIST.read_bytes())
        self.assertTrue(config["RunAtLoad"] and config["KeepAlive"])
        self.assertEqual(config["ProgramArguments"][0], "/Floki Mac/.venv/bin/python")
        self.assertEqual(config["ProgramArguments"][5], "/path with spaces/ollama")
        self.assertEqual(config["WorkingDirectory"], str(login.ROOT))
        self.assertEqual(set(config["EnvironmentVariables"]), {"PATH", "PYTHONUNBUFFERED"})

    def test_worker_waits_for_model(self):
        states = dict(dashboard="offline", worker="offline", Ollama="offline")
        self.assertEqual(list(login.needed(states)), ["dashboard", "Ollama"])
        states.update(dashboard="online", Ollama="missing model")
        self.assertEqual(list(login.needed(states)), [])
        states.update(Ollama="online")
        self.assertEqual(list(login.needed(states)), ["worker"])
        for state in ["starting", "online", "unresponsive", "different model"]:
            states.update(worker=state)
            self.assertEqual(list(login.needed(states)), [])
        states.update(dashboard="port 8765 busy")
        self.assertEqual(list(login.needed(states)), [])

    def test_no_browser_or_extra_permissions(self):
        args = login.commands(sys.executable, "/usr/local/bin/ollama", login.DEFAULT_MODEL)
        self.assertIn("--no-browser", args["dashboard"])
        self.assertEqual(args["worker"][3:], ["worker", "--model", login.DEFAULT_MODEL,
                                              "--research", "--concurrency", "2"])
        self.assertEqual(args["Ollama"], ["/usr/local/bin/ollama", "serve"])

    @patch.object(login, "launchctl")
    def test_install_twice_then_uninstall(self, ctl):
        ctl.side_effect = [False, True, True, True, True]
        login.configure(self.config)
        login.configure(self.config)
        login.configure(None)
        self.assertEqual([call.args[0] for call in ctl.call_args_list],
                         ["print", "bootstrap", "print", "print", "bootout"])
        self.assertFalse(login.PLIST.exists())

    @patch.object(login, "launchctl")
    def test_bootstrap_failure_rolls_back(self, ctl):
        ctl.side_effect = [False, RuntimeError("bootstrap failed")]
        with self.assertRaises(RuntimeError):
            login.configure(self.config)
        self.assertFalse(login.PLIST.exists())
        login.save(login.PLIST, self.config)
        ctl.side_effect = [True, True, RuntimeError("bootstrap failed"), True]
        with self.assertRaises(RuntimeError):
            login.configure(dict(self.config, ThrottleInterval=20))
        self.assertEqual(login.current(login.PLIST), self.config)

    def test_unrelated_installation_and_symlink_are_left_alone(self):
        login.save(login.PLIST, dict(self.config, WorkingDirectory="/different"))
        with self.assertRaises(ValueError):
            login.configure(None)
        self.assertTrue(login.PLIST.exists())
        link = login.PLIST.with_suffix(".link")
        link.symlink_to(login.PLIST)
        with self.assertRaises(ValueError):
            login.current(link)

    @patch.object(login, "launchctl", return_value=True)
    def test_unmanaged_service(self, ctl):
        with self.assertRaises(RuntimeError):
            login.configure(self.config)
        self.assertEqual(ctl.call_count, 1)
        self.assertFalse(login.PLIST.exists())

    def test_docker_login_pins_worker_settings_and_rejects_policy_changes(self):
        import hashlib
        policy = login.PLIST.parent / "browser profile.json"
        policy.parent.mkdir(parents=True)
        policy.write_text('{"defaultAction":"SCMP_ACT_ERRNO","syscalls":[]}')
        tools = dict(sandbox="sha256:"+"1"*64,browser="sha256:"+"2"*64,
                     socket="/some path/docker.sock",policy=str(policy),
                     digest=hashlib.sha256(policy.read_bytes()).hexdigest())
        cfg = login.definition(login.ROOT, sys.executable, "/bin/ollama", "local", tools)
        login.save(login.PLIST, cfg)
        loaded = login.login_tools(login.current(login.PLIST))
        self.assertEqual(loaded, tools)
        args = login.commands(sys.executable, "/bin/ollama", "local", loaded)
        self.assertEqual(args["worker"][-8:], ["--docker-socket",tools["socket"],
            "--sandbox-image",tools["sandbox"],"--live-browser-image",tools["browser"],
            "--browser-seccomp",str(policy)])
        self.assertNotIn("--docker-socket",args["dashboard"])
        with self.assertRaises(ValueError):
            login.docker_options(dict(tools, browser="image:latest"))
        policy.write_text('{"defaultAction":"SCMP_ACT_ERRNO","syscalls": []}')
        with self.assertRaisesRegex(ValueError,"policy changed"):
            login.docker_options(tools)

    @patch.object(login,"dashboard_state",return_value="online")
    @patch.object(login,"ollama_status",return_value={"available":True,"installed_models":["local"]})
    @patch.object(login,"worker_status")
    def test_docker_install_cannot_report_plain_worker_as_ready(self, worker, *_):
        caps = dict(models=["local"],browser=True,sandbox=True,sandbox_image="python",
                    browser_image="chromium",browser_policy="expected")
        worker.return_value = {"state":"online","capabilities":caps}
        tools = dict(sandbox="python", browser="chromium", digest="expected")
        self.assertEqual(login.health("local",tools)["worker"],"online")
        for key in ("browser","sandbox","browser_image","sandbox_image","browser_policy"):
            with patch.dict(caps,{key:False}):
                self.assertEqual(login.health("local",tools)["worker"],"different tools")

    @patch.object(login, "launchctl")
    def test_explicit_reload_restarts_unchanged_owned_service(self, ctl):
        login.save(login.PLIST, self.config)
        ctl.side_effect = [True, True, True]
        login.configure(self.config, restart=True)
        self.assertEqual([call.args[0] for call in ctl.call_args_list], ["print","bootout","bootstrap"])
        self.assertEqual(login.current(login.PLIST),self.config)
